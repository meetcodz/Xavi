import { useEffect, useRef, useState } from 'react';
import xaviIcon from '../../assets/xavi-icon.png';
import {
  AIProvider,
  AnswerMode,
  AutoTriggerMode,
  DisplayInfo,
  HotkeyMap,
  MeetingProfile,
  OverlayState,
  TonePreset,
} from '../types';
import { useCopilotSocket } from '../wsClient';
import { useSmoothText } from '../useSmoothText';

type PrepTab = 'live' | 'context' | 'history' | 'settings';

const DEFAULT_HOTKEYS: HotkeyMap = {
  toggleOverlay: 'CommandOrControl+Shift+H',
  toggleLock: 'CommandOrControl+Shift+L',
  fastReply: 'CommandOrControl+Shift+Space',
  contextReply: 'CommandOrControl+Shift+D',
  screenReply: 'CommandOrControl+Shift+S',
  reset: 'CommandOrControl+Shift+R',
};

export function PrepView() {
  const {
    connected,
    hydrated,
    backendState,
    transcripts,
    compiledBrief,
    liveInsights,
    meetingSummary,
    followUpDraft,
    meetings,
    selectedMeeting,
    setSelectedMeeting,
    sources,
    profiles,
    audioLevel,
    answer,
    statusLog,
    send,
  } = useCopilotSocket();
  const smooth = useSmoothText(answer.whatToSay, answer.isStreaming, answer.id);

  const [tab, setTab] = useState<PrepTab>('live');
  const [meetingTitle, setMeetingTitle] = useState('');
  const [repoPath, setRepoPath] = useState('');
  const [prRef, setPrRef] = useState('');
  const [importUrl, setImportUrl] = useState('');
  const [profileName, setProfileName] = useState('');
  const [contextText, setContextText] = useState('');
  const [tone, setTone] = useState<TonePreset>('conversational');
  const [profile, setProfile] = useState<MeetingProfile>('general');
  const [provider, setProvider] = useState<AIProvider>('gemini');
  const [ollamaModel, setOllamaModel] = useState('llama3.2');
  const [openaiBaseUrl, setOpenaiBaseUrl] = useState('https://api.groq.com/openai/v1');
  const [openaiModel, setOpenaiModel] = useState('llama-3.3-70b-versatile');
  const [whisperModel, setWhisperModel] = useState('base.en');
  const [whisperLanguage, setWhisperLanguage] = useState('en');
  const [useSileroVad, setUseSileroVad] = useState(true);
  const [useHybridEmbeddings, setUseHybridEmbeddings] = useState(false);
  const [defaultMode, setDefaultMode] = useState<AnswerMode>('context');
  const [autoTriggerMode, setAutoTriggerMode] = useState<AutoTriggerMode>('questions');
  const [includeMic, setIncludeMic] = useState(false);
  const [skipFiller, setSkipFiller] = useState(true);
  const [speakerDeviceIndex, setSpeakerDeviceIndex] = useState<number | null>(null);
  const [micDeviceIndex, setMicDeviceIndex] = useState<number | null>(null);
  const [testQuestion, setTestQuestion] = useState('');
  const [historyQuery, setHistoryQuery] = useState('');
  const [copiedSummary, setCopiedSummary] = useState(false);
  const [copiedFollowUp, setCopiedFollowUp] = useState(false);
  const [isDragOver, setIsDragOver] = useState(false);
  const [apiKeyInput, setApiKeyInput] = useState('');
  const [openaiKeyInput, setOpenaiKeyInput] = useState('');
  const [hasStoredKey, setHasStoredKey] = useState(false);
  const [hasStoredOpenaiKey, setHasStoredOpenaiKey] = useState(false);
  const [hotkeys, setHotkeys] = useState<HotkeyMap>(DEFAULT_HOTKEYS);
  const [hotkeyStatus, setHotkeyStatus] = useState('');
  const [detectMeetings, setDetectMeetings] = useState(() => localStorage.getItem('xavi:detectMeetings') === '1');
  const [detectedCall, setDetectedCall] = useState<{ app: string; title: string } | null>(null);
  const [hudOpacity, setHudOpacity] = useState(() => Number(localStorage.getItem('xavi:hudOpacity') || 0.68));
  const [hudFontSize, setHudFontSize] = useState(() => Number(localStorage.getItem('xavi:hudFontSize') || 14));
  const [displays, setDisplays] = useState<DisplayInfo[]>([]);
  const [selectedDisplay, setSelectedDisplay] = useState<number>(0);
  const [overlayState, setOverlayState] = useState<OverlayState>({
    isClickThrough: true,
    isContentProtected: true,
    isPrepProtected: false,
    isVisible: true,
  });

  const didHydrateRef = useRef(false);
  const isDirtyRef = useRef(false);
  const markDirty = () => {
    isDirtyRef.current = true;
  };
  useEffect(() => {
    if (!hydrated || didHydrateRef.current) return;
    didHydrateRef.current = true;
    setMeetingTitle(backendState.meetingTitle);
    setRepoPath(backendState.repoPath);
    setTone(backendState.tone);
    setProfile(backendState.profile);
    setProvider(backendState.provider);
    setOllamaModel(backendState.ollamaModel);
    setOpenaiBaseUrl(backendState.openaiBaseUrl);
    setOpenaiModel(backendState.openaiModel);
    setWhisperModel(backendState.whisperModel);
    setWhisperLanguage(backendState.whisperLanguage);
    setUseSileroVad(backendState.useSileroVad);
    setUseHybridEmbeddings(backendState.useHybridEmbeddings);
    setDefaultMode(backendState.defaultMode);
    setAutoTriggerMode(backendState.autoTriggerMode);
    setIncludeMic(backendState.includeMic);
    setSkipFiller(backendState.skipFiller);
    setSpeakerDeviceIndex(backendState.speakerDeviceIndex);
    setMicDeviceIndex(backendState.micDeviceIndex);
    if (compiledBrief) setContextText(compiledBrief);
  }, [hydrated, backendState, compiledBrief]);

  const prevCompiledRef = useRef(compiledBrief);
  useEffect(() => {
    if (didHydrateRef.current && compiledBrief !== prevCompiledRef.current) {
      prevCompiledRef.current = compiledBrief;
      setContextText(compiledBrief);
    }
  }, [compiledBrief]);

  useEffect(() => {
    window.copilotAPI?.getOverlayState().then(setOverlayState);
    window.copilotAPI?.hasStoredGeminiKey().then(setHasStoredKey);
    window.copilotAPI?.hasStoredOpenaiKey?.().then(setHasStoredOpenaiKey);
    window.copilotAPI?.getHotkeys?.().then((hk) => {
      if (hk) setHotkeys(hk);
    });
    window.copilotAPI?.getDisplays().then((list) => {
      setDisplays(list || []);
      const primary = list?.find((d) => d.isPrimary) || list?.[0];
      if (primary) setSelectedDisplay(primary.id);
    });
    return window.copilotAPI?.onOverlayState(setOverlayState);
  }, []);

  useEffect(() => {
    if (!detectMeetings) {
      setDetectedCall(null);
      return;
    }
    let cancelled = false;
    const poll = async () => {
      const res = await window.copilotAPI?.checkActiveMeeting?.();
      if (!cancelled) {
        setDetectedCall(res?.detected ? { app: res.app, title: res.title } : null);
      }
    };
    poll();
    const timer = window.setInterval(poll, 15000);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [detectMeetings]);

  useEffect(() => {
    if (tab === 'history' && connected) {
      send({ type: 'list_meetings', query: historyQuery });
    }
    if (tab === 'context' && connected) {
      send({ type: 'list_sources' });
      send({ type: 'list_profiles' });
    }
  }, [tab, connected, historyQuery, send]);

  const handleSaveSettings = () => {
    isDirtyRef.current = false;
    send({
      type: 'set_context',
      meetingTitle,
      context: contextText,
      tone,
      profile,
      provider,
      ollamaModel,
      openaiBaseUrl,
      openaiModel,
      whisperModel,
      whisperLanguage,
      useSileroVad,
      useHybridEmbeddings,
      repoPath,
      defaultMode,
      autoTriggerMode,
      includeMic,
      skipFiller,
      speakerDeviceIndex,
      micDeviceIndex,
    });
  };

  const handleSaveApiKey = async () => {
    const trimmed = apiKeyInput.trim();
    const res = await window.copilotAPI?.setStoredGeminiKey(trimmed);
    if (res?.ok) {
      setHasStoredKey(Boolean(trimmed));
      send({ type: 'set_api_key', apiKey: trimmed });
      setApiKeyInput('');
    }
  };

  const handleSaveOpenaiKey = async () => {
    const trimmed = openaiKeyInput.trim();
    const res = await window.copilotAPI?.setStoredOpenaiKey?.(trimmed);
    if (res?.ok) {
      setHasStoredOpenaiKey(Boolean(trimmed));
      send({
        type: 'set_openai_config',
        baseUrl: openaiBaseUrl,
        model: openaiModel,
        apiKey: trimmed,
      });
      setOpenaiKeyInput('');
    }
  };

  const handleSaveHotkeys = async () => {
    const res = await window.copilotAPI?.setHotkeys?.(hotkeys);
    if (res?.ok) {
      setHotkeyStatus('Hotkeys saved.');
      setHotkeys(res.hotkeys);
    } else if (res) {
      setHotkeyStatus(`Failed to bind: ${(res.failed || []).join(', ')}. Reverted.`);
      setHotkeys(res.hotkeys);
    }
  };

  const handleResetHotkeys = async () => {
    const res = await window.copilotAPI?.resetHotkeys?.();
    if (res?.ok) {
      setHotkeys(res.hotkeys);
      setHotkeyStatus('Reset to default hotkeys.');
    }
  };

  const handleImportDoc = async () => {
    const doc = await window.copilotAPI?.importDocument();
    if (doc) {
      send({
        type: 'import_document',
        name: doc.name,
        content: doc.content,
        filePath: doc.filePath || '',
      });
    }
  };

  const handleImportCalendar = async () => {
    const cal = await window.copilotAPI?.importCalendar?.();
    if (cal?.content) {
      send({ type: 'import_ics', name: cal.name, content: cal.content });
    }
  };

  const handlePickRepo = async () => {
    const dir = await window.copilotAPI?.selectDirectory();
    if (dir) {
      setRepoPath(dir);
      send({ type: 'index_folder', repoPath: dir });
    }
  };

  const handleDropContext = async (e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setIsDragOver(false);
    const files = Array.from(e.dataTransfer.files || []);
    for (const file of files) {
      try {
        const filePath = window.copilotAPI?.getPathForFile(file);
        if (!filePath) continue;
        const result = await window.copilotAPI?.importDroppedPath(filePath);
        if (!result) continue;
        if (result.kind === 'folder') {
          setRepoPath(result.path);
          send({ type: 'index_folder', repoPath: result.path });
        } else {
          send({
            type: 'import_document',
            name: result.name,
            content: result.content,
            filePath: result.filePath || '',
          });
        }
      } catch {
        // ignore unreadable drop item
      }
    }
  };

  const handleToggleListening = () => {
    if (backendState.isListening) {
      send({ type: 'stop_listening' });
    } else {
      handleSaveSettings();
      send({ type: 'start_listening' });
    }
  };

  const handleTestQuestion = (mode: AnswerMode) => {
    if (!testQuestion.trim()) return;
    if (isDirtyRef.current) handleSaveSettings();
    send({ type: 'trigger_answer', question: testQuestion.trim(), mode });
  };

  const handleSaveProfile = () => {
    const label = profileName.trim() || meetingTitle.trim();
    if (!label) return;
    send({
      type: 'save_profile',
      name: label,
      context: contextText,
      repoPath,
      tone,
      profile,
      provider,
      ollamaModel,
      openaiBaseUrl,
      openaiModel,
      defaultMode,
      autoTriggerMode,
    });
    setProfileName('');
  };

  const handleOpacityChange = (val: number) => {
    setHudOpacity(val);
    localStorage.setItem('xavi:hudOpacity', String(val));
  };

  const handleFontSizeChange = (val: number) => {
    setHudFontSize(val);
    localStorage.setItem('xavi:hudFontSize', String(val));
  };

  const handleToggleDetectMeetings = (checked: boolean) => {
    setDetectMeetings(checked);
    localStorage.setItem('xavi:detectMeetings', checked ? '1' : '0');
  };

  const exportMarkdown = (title: string, content: string) => {
    const blob = new Blob([content], { type: 'text/markdown;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${title.toLowerCase().replace(/[^a-z0-9]+/g, '-') || 'xavi-notes'}.md`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const providerLabel =
    backendState.provider === 'ollama'
      ? `Ollama · ${backendState.ollamaModel}`
      : backendState.provider === 'openai'
      ? backendState.openaiModel
      : backendState.hasGeminiKey
      ? 'Gemini 2.5 Flash'
      : '';

  return (
    <div className="prep-root">
      <div className="prep-container">
        {/* Header */}
        <div className="prep-header">
          <div className="prep-brand prep-title">
            <img src={xaviIcon} alt="Xavi logo" className="prep-logo" />
            <div>
              <h1>Xavi</h1>
              <p>Real-time AI meeting assistant — private overlay, live notes &amp; context-aware replies.</p>
            </div>
          </div>
          <div className="header-status">
            {!connected ? (
              <span className="header-status-muted">Connecting…</span>
            ) : providerLabel ? (
              <span className="header-status-text">{providerLabel}</span>
            ) : (
              <button
                className="header-status-link"
                onClick={() => setTab('settings')}
              >
                Configure API key
              </button>
            )}
          </div>
        </div>

        {/* Navigation Tabs */}
        <div className="tabs-bar" role="tablist">
          {(['live', 'context', 'history', 'settings'] as PrepTab[]).map((t) => (
            <button
              key={t}
              role="tab"
              aria-selected={tab === t}
              className={`tab-btn ${tab === t ? 'active' : ''}`}
              onClick={() => setTab(t)}
            >
              {t === 'live'
                ? 'Live Meeting'
                : t === 'context'
                ? 'Context & Docs'
                : t === 'history'
                ? 'History'
                : 'Settings'}
            </button>
          ))}
        </div>

        {/* Active Call Notice */}
        {detectedCall && !backendState.isListening && (
          <div className="banner-notice">
            <span>
              Active call detected: <strong style={{ color: '#f4f4f5' }}>{detectedCall.title}</strong>
            </span>
            <div className="row">
              <button className="btn btn-xs btn-live" onClick={handleToggleListening} disabled={!connected}>
                Start Listening
              </button>
              <button className="btn btn-xs" onClick={() => setTab('context')}>
                Pick Profile
              </button>
              <button className="btn btn-xs" onClick={() => setDetectedCall(null)}>
                Dismiss
              </button>
            </div>
          </div>
        )}

        {/* TAB: LIVE */}
        {tab === 'live' && (
          <>
            <div className="panel">
              <div className="panel-header">
                <input
                  type="text"
                  className="flex-input"
                  style={{ maxWidth: 340 }}
                  placeholder="Meeting title (e.g. Weekly Sync, Interview)"
                  value={meetingTitle}
                  onChange={(e) => setMeetingTitle(e.target.value)}
                />
                <div className="row">
                  {backendState.isListening && (
                    <div className="signal-meter" title="Live audio signal">
                      <div
                        className="signal-meter-fill"
                        style={{ width: `${Math.round(audioLevel * 100)}%` }}
                      />
                    </div>
                  )}
                  <button
                    className={`btn ${backendState.isListening ? 'btn-danger' : 'btn-live'}`}
                    onClick={handleToggleListening}
                    disabled={!connected}
                  >
                    {backendState.isListening ? 'Stop Listening' : 'Start Listening'}
                  </button>
                  <button
                    className="btn"
                    onClick={() => send({ type: 'clear_transcript' })}
                    disabled={!connected}
                  >
                    New Meeting
                  </button>
                </div>
              </div>

              <div className="row-nowrap">
                <input
                  type="text"
                  className="flex-input"
                  placeholder="Ask Xavi or simulate a question from the meeting..."
                  value={testQuestion}
                  onChange={(e) => setTestQuestion(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') handleTestQuestion(defaultMode);
                  }}
                />
                <button
                  className="btn btn-primary"
                  onClick={() => handleTestQuestion('context')}
                  disabled={!connected}
                >
                  Ask (Context)
                </button>
                <button
                  className="btn"
                  onClick={() => handleTestQuestion('fast')}
                  disabled={!connected}
                >
                  Fast Reply
                </button>
              </div>

              {(smooth.text || smooth.isRevealing) && (
                <div className="preview-box">
                  <div className="preview-meta tabular">
                    {smooth.isRevealing ? `Streaming · ${answer.source}...` : `Reply · ${answer.source}`}
                    {answer.ttftMs ? ` · ${answer.ttftMs}ms` : ''}
                    {answer.howToSay ? ` — ${answer.howToSay}` : ''}
                  </div>
                  <div>
                    {smooth.text || 'Waiting for first token...'}
                    {smooth.isRevealing && <span className="hud-caret" />}
                  </div>
                </div>
              )}

              <div className="transcript-log">
                {transcripts.length === 0 ? (
                  <span className="helper-text">Live transcript will appear here once listening starts.</span>
                ) : (
                  transcripts.map((t) => (
                    <div key={t.id}>
                      <span className={t.speaker === 'You' ? 'speaker-you' : 'speaker-them'}>
                        {t.speaker || 'Them'}:
                      </span>{' '}
                      {t.text}
                    </div>
                  ))
                )}
              </div>
            </div>

            {liveInsights && (
              <div className="panel">
                <div className="panel-header">
                  <span className="panel-title">Live Action Items &amp; Decisions</span>
                </div>
                <div style={{ whiteSpace: 'pre-wrap', fontSize: 12.5, lineHeight: 1.55, color: '#d4d4d8' }}>
                  {liveInsights}
                </div>
              </div>
            )}

            <div className="panel">
              <div className="panel-header">
                <span className="panel-title">Meeting Notes &amp; Post-Call Follow-Up</span>
                <div className="row">
                  <button
                    className="btn btn-primary"
                    onClick={() => send({ type: 'generate_summary' })}
                    disabled={!connected}
                  >
                    Generate Summary
                  </button>
                  <button
                    className="btn"
                    onClick={() => send({ type: 'generate_follow_up' })}
                    disabled={!connected || !meetingSummary}
                  >
                    Draft Follow-Up
                  </button>
                  <button
                    className="btn"
                    onClick={async () => {
                      await navigator.clipboard.writeText(meetingSummary);
                      setCopiedSummary(true);
                      setTimeout(() => setCopiedSummary(false), 1500);
                    }}
                    disabled={!meetingSummary}
                  >
                    {copiedSummary ? 'Copied' : 'Copy Notes'}
                  </button>
                  <button
                    className="btn"
                    onClick={() =>
                      exportMarkdown(
                        meetingTitle || `xavi-notes-${new Date().toISOString().slice(0, 10)}`,
                        meetingSummary
                      )
                    }
                    disabled={!meetingSummary}
                  >
                    Export .md
                  </button>
                </div>
              </div>

              <textarea
                readOnly
                placeholder="Notes auto-save when you stop listening (3+ turns), or click 'Generate Summary' anytime."
                value={meetingSummary}
                style={{ minHeight: 120 }}
              />

              {followUpDraft && (
                <div className="preview-box">
                  <div className="panel-header">
                    <span className="preview-meta">Follow-Up Message Draft</span>
                    <button
                      className="btn btn-xs"
                      onClick={async () => {
                        await navigator.clipboard.writeText(followUpDraft);
                        setCopiedFollowUp(true);
                        setTimeout(() => setCopiedFollowUp(false), 1500);
                      }}
                    >
                      {copiedFollowUp ? 'Copied' : 'Copy Draft'}
                    </button>
                  </div>
                  <div style={{ whiteSpace: 'pre-wrap' }}>{followUpDraft}</div>
                </div>
              )}
            </div>
          </>
        )}

        {/* TAB: CONTEXT */}
        {tab === 'context' && (
          <>
            <div className="panel">
              <div className="panel-header">
                <span className="panel-title">Saved Prep Profiles</span>
                <div className="row">
                  <button className="btn" onClick={handleImportCalendar} disabled={!connected}>
                    Import .ics
                  </button>
                </div>
              </div>
              <div className="row-nowrap">
                <input
                  type="text"
                  className="flex-input"
                  placeholder="Profile name (e.g. System Design Interview, Client Demo)"
                  value={profileName}
                  onChange={(e) => setProfileName(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') handleSaveProfile();
                  }}
                />
                <button
                  className="btn"
                  onClick={handleSaveProfile}
                  disabled={!connected || (!profileName.trim() && !meetingTitle.trim())}
                >
                  Save Profile
                </button>
              </div>
              {profiles.length > 0 && (
                <div className="profile-chip-row">
                  {profiles.map((p) => (
                    <span key={p.id} className="profile-chip">
                      <span
                        onClick={() => send({ type: 'load_profile', profileId: p.id })}
                        title={`Load ${p.name}`}
                      >
                        {p.name}
                      </span>
                      <button
                        className="profile-chip-del"
                        aria-label={`Delete ${p.name}`}
                        onClick={(e) => {
                          e.stopPropagation();
                          send({ type: 'delete_profile', profileId: p.id });
                        }}
                      >
                        ×
                      </button>
                    </span>
                  ))}
                </div>
              )}
            </div>

            <div
              className={`panel ${isDragOver ? 'drag-over' : ''}`}
              onDragOver={(e) => {
                e.preventDefault();
                setIsDragOver(true);
              }}
              onDragLeave={() => setIsDragOver(false)}
              onDrop={handleDropContext}
            >
              <div className="panel-header">
                <span className="panel-title">Meeting Brief &amp; Talking Points</span>
                <div className="row">
                  <button className="btn" onClick={handlePickRepo} disabled={!connected}>
                    Add Folder
                  </button>
                  <button className="btn" onClick={handleImportDoc} disabled={!connected}>
                    Import File
                  </button>
                  <button className="btn btn-primary" onClick={handleSaveSettings} disabled={!connected}>
                    Save Context
                  </button>
                </div>
              </div>
              <textarea
                placeholder="Paste your agenda, talking points, product facts, or drag & drop PDF, DOCX, Markdown, text files, or folders from File Explorer here."
                value={contextText}
                onChange={(e) => {
                  markDirty();
                  setContextText(e.target.value);
                }}
                style={{ minHeight: 165 }}
              />
              <div className="row-nowrap">
                <input
                  type="text"
                  className="flex-input"
                  placeholder="Optional public web URL (https://...) to index as context"
                  value={importUrl}
                  onChange={(e) => setImportUrl(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && importUrl.trim()) {
                      send({ type: 'import_url', url: importUrl.trim() });
                      setImportUrl('');
                    }
                  }}
                />
                <button
                  className="btn"
                  onClick={() => {
                    if (!importUrl.trim()) return;
                    send({ type: 'import_url', url: importUrl.trim() });
                    setImportUrl('');
                  }}
                  disabled={!connected || !importUrl.trim()}
                >
                  Import URL
                </button>
              </div>
              <span className="helper-text">
                {statusLog ||
                  (repoPath
                    ? `Indexed folder: ${repoPath}`
                    : 'Supports .pdf, .docx, .md, .txt, .diff, .json, .yaml, URLs, and folders.')}
              </span>
            </div>

            <div className="panel">
              <div className="panel-header">
                <span className="panel-title">Indexed Sources ({sources.length})</span>
                <button
                  className="btn btn-xs"
                  onClick={() => send({ type: 'list_sources' })}
                  disabled={!connected}
                >
                  Refresh
                </button>
              </div>
              {sources.length === 0 ? (
                <span className="helper-text">No documents or folders indexed yet.</span>
              ) : (
                <div className="source-list">
                  {sources.map((s) => (
                    <div key={s.id} className="source-row">
                      <span className="source-name" title={s.origin}>
                        {s.name}
                      </span>
                      <span className="source-tag">{s.kind}</span>
                      <span className="helper-text tabular">{s.chunk_count} chunks</span>
                      <button
                        className="btn btn-xs btn-danger"
                        onClick={() => send({ type: 'delete_source', sourceId: s.id })}
                      >
                        Remove
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="panel">
              <div className="panel-header">
                <span className="panel-title">Optional: Developer / Repository &amp; PR Context</span>
                <div className="row">
                  <button className="btn" onClick={handlePickRepo}>
                    Browse Folder
                  </button>
                  <button
                    className="btn"
                    onClick={() => send({ type: 'compile_brief', repoPath, extraNotes: contextText })}
                    disabled={!connected}
                  >
                    Summarize Repo / PR
                  </button>
                </div>
              </div>
              <input
                type="text"
                placeholder="Optional local Git repository path"
                value={repoPath}
                onChange={(e) => setRepoPath(e.target.value)}
              />
              <div className="row-nowrap">
                <input
                  type="text"
                  className="flex-input"
                  placeholder="Optional GitHub PR # or URL (via gh CLI)"
                  value={prRef}
                  onChange={(e) => setPrRef(e.target.value)}
                />
                <button
                  className="btn"
                  onClick={() =>
                    prRef.trim() &&
                    send({ type: 'import_github_pr', prRef: prRef.trim(), repoPath })
                  }
                  disabled={!connected || !prRef.trim()}
                >
                  Import GitHub PR
                </button>
              </div>
            </div>
          </>
        )}

        {/* TAB: HISTORY */}
        {tab === 'history' && (
          <div className="panel">
            <div className="panel-header">
              <span className="panel-title">Saved Meetings (SQLite FTS5)</span>
              <input
                type="text"
                style={{ width: 260 }}
                placeholder="Search transcripts & summaries..."
                value={historyQuery}
                onChange={(e) => setHistoryQuery(e.target.value)}
              />
            </div>

            {meetings.length === 0 ? (
              <div className="helper-text">
                No saved meetings found. Start listening in the Live tab to automatically archive calls.
              </div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                {meetings.map((m) => (
                  <div
                    key={m.id}
                    className={`history-item ${selectedMeeting?.id === m.id ? 'selected' : ''}`}
                    onClick={() => send({ type: 'get_meeting', meetingId: m.id })}
                  >
                    <div>
                      <div className="history-title">{m.title}</div>
                      <div className="history-meta">
                        {new Date(m.started_at).toLocaleString()} · {m.profile} · {m.turn_count} turns
                        {m.suggestion_count ? ` · ${m.suggestion_count} replies` : ''}
                        {m.has_summary ? ' · Summary saved' : ''}
                      </div>
                    </div>
                    <button
                      className="btn btn-danger"
                      onClick={(e) => {
                        e.stopPropagation();
                        if (selectedMeeting?.id === m.id) setSelectedMeeting(null);
                        send({ type: 'delete_meeting', meetingId: m.id });
                      }}
                    >
                      Delete
                    </button>
                  </div>
                ))}
              </div>
            )}

            {selectedMeeting && (
              <div className="preview-box" style={{ marginTop: 4 }}>
                <div className="panel-header">
                  <strong>{selectedMeeting.title}</strong>
                  {selectedMeeting.summary_md && (
                    <button
                      className="btn btn-xs"
                      onClick={() => exportMarkdown(selectedMeeting.title, selectedMeeting.summary_md)}
                    >
                      Export .md
                    </button>
                  )}
                </div>
                {selectedMeeting.summary_md ? (
                  <div style={{ whiteSpace: 'pre-wrap' }}>{selectedMeeting.summary_md}</div>
                ) : (
                  <div className="helper-text">No summary saved for this call yet.</div>
                )}
                {selectedMeeting.suggestions && selectedMeeting.suggestions.length > 0 && (
                  <div style={{ marginTop: 6 }}>
                    <div className="preview-meta">Saved Replies ({selectedMeeting.suggestions.length})</div>
                    {selectedMeeting.suggestions.map((s) => (
                      <div key={s.id} className="suggestion-card">
                        <span className="helper-text">Q: {s.question}</span>
                        <span>{s.what_to_say}</span>
                      </div>
                    ))}
                  </div>
                )}
                {selectedMeeting.utterances.length > 0 && (
                  <div className="transcript-log" style={{ marginTop: 4 }}>
                    {selectedMeeting.utterances.map((u) => (
                      <div key={u.id}>
                        <span className={u.speaker === 'You' ? 'speaker-you' : 'speaker-them'}>
                          {u.speaker}:
                        </span>{' '}
                        {u.text}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>
        )}

        {/* TAB: SETTINGS */}
        {tab === 'settings' && (
          <>
            <div className="panel">
              <div className="panel-header">
                <span className="panel-title">AI Provider &amp; Behavior</span>
                <button className="btn btn-primary" onClick={handleSaveSettings} disabled={!connected}>
                  Save Settings
                </button>
              </div>
              <div className="settings-grid">
                <label className="field-label">
                  Provider
                  <select value={provider} onChange={(e) => { markDirty(); setProvider(e.target.value as AIProvider); }}>
                    <option value="gemini">Gemini Flash (Cloud)</option>
                    <option value="openai">OpenAI-Compatible (Groq / OpenRouter / LM Studio)</option>
                    <option value="ollama">Ollama (Local / Offline)</option>
                  </select>
                </label>
                {provider === 'ollama' && (
                  <label className="field-label">
                    Ollama Model
                    <input
                      type="text"
                      list="ollama-models-list"
                      value={ollamaModel}
                      onChange={(e) => setOllamaModel(e.target.value)}
                      placeholder="llama3.2"
                    />
                    <datalist id="ollama-models-list">
                      {backendState.ollamaModels.map((m) => (
                        <option key={m} value={m} />
                      ))}
                    </datalist>
                  </label>
                )}
                {provider === 'openai' && (
                  <>
                    <label className="field-label">
                      Base URL
                      <input
                        type="text"
                        value={openaiBaseUrl}
                        onChange={(e) => setOpenaiBaseUrl(e.target.value)}
                        placeholder="https://api.groq.com/openai/v1"
                      />
                    </label>
                    <label className="field-label">
                      Model
                      <input
                        type="text"
                        value={openaiModel}
                        onChange={(e) => setOpenaiModel(e.target.value)}
                        placeholder="llama-3.3-70b-versatile"
                      />
                    </label>
                  </>
                )}
                <label className="field-label">
                  Meeting Type
                  <select value={profile} onChange={(e) => { markDirty(); setProfile(e.target.value as MeetingProfile); }}>
                    <option value="general">General</option>
                    <option value="standup">Standup</option>
                    <option value="pr_review">Tech / PR Review</option>
                    <option value="client">Client / Pitch</option>
                    <option value="interview">Interview</option>
                  </select>
                </label>
                <label className="field-label">
                  Tone
                  <select value={tone} onChange={(e) => { markDirty(); setTone(e.target.value as TonePreset); }}>
                    <option value="conversational">Natural</option>
                    <option value="confident">Direct</option>
                    <option value="technical">Technical</option>
                    <option value="collaborative">Collaborative</option>
                  </select>
                </label>
                <label className="field-label">
                  Auto-Reply Mode
                  <select
                    value={autoTriggerMode}
                    onChange={(e) => setAutoTriggerMode(e.target.value as AutoTriggerMode)}
                  >
                    <option value="questions">Questions Only</option>
                    <option value="always">Every Turn</option>
                    <option value="manual">Manual Hotkey Only</option>
                  </select>
                </label>
                <label className="field-label">
                  Default Engine
                  <select value={defaultMode} onChange={(e) => setDefaultMode(e.target.value as AnswerMode)}>
                    <option value="context">Context Grounded</option>
                    <option value="fast">Fast General</option>
                  </select>
                </label>
              </div>

              <div className="row" style={{ alignItems: 'flex-end' }}>
                <label className="field-label" style={{ flex: 1 }}>
                  Encrypted Gemini API Key (OS safeStorage{hasStoredKey ? ' · saved' : ''})
                  <input
                    type="password"
                    placeholder={
                      hasStoredKey ? '•••••••••••••••• (enter new key to replace)' : 'Paste AI Studio API key'
                    }
                    value={apiKeyInput}
                    onChange={(e) => setApiKeyInput(e.target.value)}
                  />
                </label>
                <button className="btn" onClick={handleSaveApiKey}>
                  Save Key
                </button>
              </div>

              <div className="row" style={{ alignItems: 'flex-end' }}>
                <label className="field-label" style={{ flex: 1 }}>
                  Encrypted OpenAI-Compatible API Key (Groq / OpenRouter / OpenAI{hasStoredOpenaiKey ? ' · saved' : ''})
                  <input
                    type="password"
                    placeholder={
                      hasStoredOpenaiKey
                        ? '•••••••••••••••• (enter new key to replace)'
                        : 'Optional — not needed for local LM Studio'
                    }
                    value={openaiKeyInput}
                    onChange={(e) => setOpenaiKeyInput(e.target.value)}
                  />
                </label>
                <button className="btn" onClick={handleSaveOpenaiKey}>
                  Save Key
                </button>
              </div>
            </div>

            <div className="panel">
              <div className="panel-header">
                <span className="panel-title">Speech-to-Text, Audio &amp; Privacy</span>
                <button className="btn" onClick={() => send({ type: 'refresh_probes' })} disabled={!connected}>
                  Refresh Devices
                </button>
              </div>

              <div className="settings-grid">
                <label className="field-label">
                  Whisper Model
                  <select value={whisperModel} onChange={(e) => setWhisperModel(e.target.value)}>
                    <option value="tiny.en">tiny.en (fastest)</option>
                    <option value="base.en">base.en (balanced)</option>
                    <option value="small.en">small.en (accurate)</option>
                    <option value="base">base (multilingual)</option>
                    <option value="small">small (multilingual)</option>
                  </select>
                </label>
                <label className="field-label">
                  Transcription Language
                  <select value={whisperLanguage} onChange={(e) => setWhisperLanguage(e.target.value)}>
                    <option value="en">English (en)</option>
                    <option value="auto">Auto-detect</option>
                    <option value="hi">Hindi (hi)</option>
                    <option value="es">Spanish (es)</option>
                    <option value="fr">French (fr)</option>
                    <option value="de">German (de)</option>
                  </select>
                </label>
              </div>

              <div className="row" style={{ gap: 18 }}>
                <label className="check-label">
                  <input type="checkbox" checked={useSileroVad} onChange={(e) => setUseSileroVad(e.target.checked)} />
                  Silero VAD ONNX gating
                </label>
                <label className="check-label">
                  <input
                    type="checkbox"
                    checked={useHybridEmbeddings}
                    onChange={(e) => setUseHybridEmbeddings(e.target.checked)}
                  />
                  Hybrid semantic search (embeddings)
                </label>
                <label className="check-label">
                  <input type="checkbox" checked={skipFiller} onChange={(e) => setSkipFiller(e.target.checked)} />
                  Skip filler (&quot;yeah&quot;, &quot;got it&quot;)
                </label>
                <label className="check-label">
                  <input type="checkbox" checked={includeMic} onChange={(e) => setIncludeMic(e.target.checked)} />
                  Include my mic
                </label>
                <label className="check-label">
                  <input
                    type="checkbox"
                    checked={detectMeetings}
                    onChange={(e) => handleToggleDetectMeetings(e.target.checked)}
                  />
                  Detect active call apps
                </label>
              </div>

              <div className="row">
                <select
                  value={speakerDeviceIndex === null ? '' : String(speakerDeviceIndex)}
                  onChange={(e) =>
                    setSpeakerDeviceIndex(e.target.value === '' ? null : Number(e.target.value))
                  }
                  aria-label="Speaker Device"
                >
                  <option value="">Speakers: Default Output</option>
                  {backendState.audioDevices.map((dev) => (
                    <option key={dev.index} value={dev.index}>
                      {dev.name}
                    </option>
                  ))}
                </select>
                {includeMic && (
                  <select
                    value={micDeviceIndex === null ? '' : String(micDeviceIndex)}
                    onChange={(e) =>
                      setMicDeviceIndex(e.target.value === '' ? null : Number(e.target.value))
                    }
                    aria-label="Mic Device"
                  >
                    <option value="">Mic: Default Input</option>
                    {backendState.micDevices.map((dev) => (
                      <option key={dev.index} value={dev.index}>
                        {dev.name}
                      </option>
                    ))}
                  </select>
                )}
                {displays.length > 1 && (
                  <select
                    value={selectedDisplay}
                    onChange={(e) => {
                      const id = Number(e.target.value);
                      setSelectedDisplay(id);
                      window.copilotAPI?.setDisplay(id);
                    }}
                    aria-label="Display"
                  >
                    {displays.map((d) => (
                      <option key={d.id} value={d.id}>
                        {d.label} ({d.width}x{d.height}){d.isPrimary ? ' - Primary' : ''}
                      </option>
                    ))}
                  </select>
                )}
              </div>

              <div className="row" style={{ gap: 24 }}>
                <label className="field-label">
                  <span className="tabular">Overlay Opacity · {Math.round(hudOpacity * 100)}%</span>
                  <input
                    type="range"
                    min={0.35}
                    max={0.95}
                    step={0.05}
                    value={hudOpacity}
                    onChange={(e) => handleOpacityChange(Number(e.target.value))}
                  />
                </label>
                <label className="field-label">
                  <span className="tabular">Overlay Font Size · {hudFontSize}px</span>
                  <input
                    type="range"
                    min={12}
                    max={18}
                    step={1}
                    value={hudFontSize}
                    onChange={(e) => handleFontSizeChange(Number(e.target.value))}
                  />
                </label>
              </div>

              <div className="row">
                <button
                  className="btn"
                  onClick={() => window.copilotAPI?.setClickThrough(!overlayState.isClickThrough)}
                >
                  {overlayState.isClickThrough ? 'Unlock Overlay' : 'Lock Overlay'}
                </button>
                <button
                  className="btn"
                  onClick={() =>
                    window.copilotAPI?.setContentProtection(!overlayState.isContentProtected)
                  }
                >
                  {overlayState.isContentProtected ? 'Overlay Share: Hidden' : 'Overlay Share: Visible'}
                </button>
                <button
                  className="btn"
                  onClick={() => window.copilotAPI?.setPrepProtection(!overlayState.isPrepProtected)}
                >
                  {overlayState.isPrepProtected
                    ? 'Control Window Share: Hidden'
                    : 'Control Window Share: Visible'}
                </button>
                <button className="btn" onClick={() => window.copilotAPI?.toggleOverlayVisibility()}>
                  Show / Hide Overlay
                </button>
              </div>
            </div>

            <div className="panel">
              <div className="panel-header">
                <span className="panel-title">Global Hotkeys</span>
                <div className="row">
                  <button className="btn btn-xs" onClick={handleResetHotkeys}>
                    Reset Defaults
                  </button>
                  <button className="btn btn-xs btn-primary" onClick={handleSaveHotkeys}>
                    Save Hotkeys
                  </button>
                </div>
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                {(
                  [
                    ['toggleOverlay', 'Hide / Show overlay'],
                    ['toggleLock', 'Lock / Unlock overlay'],
                    ['fastReply', 'Fast reply'],
                    ['contextReply', 'Context reply'],
                    ['screenReply', 'Screen-aware reply'],
                    ['reset', 'Cancel & reset'],
                  ] as [keyof HotkeyMap, string][]
                ).map(([key, label]) => (
                  <div key={key} className="hotkey-row">
                    <span>{label}</span>
                    <input
                      type="text"
                      value={hotkeys[key]}
                      onChange={(e) => setHotkeys((prev) => ({ ...prev, [key]: e.target.value }))}
                    />
                  </div>
                ))}
              </div>
              <span className="helper-text">
                {hotkeyStatus || 'Overlay nudging stays fixed on Ctrl+Shift+Arrow Keys.'}
              </span>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
