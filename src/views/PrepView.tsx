import { useEffect, useRef, useState } from 'react';
import xaviIcon from '../../assets/xavi-icon.png';
import {
  AIProvider,
  AnswerMode,
  AutoTriggerMode,
  DisplayInfo,
  MeetingProfile,
  OverlayState,
  TonePreset,
} from '../types';
import { useCopilotSocket } from '../wsClient';
import { useSmoothText } from '../useSmoothText';

type PrepTab = 'live' | 'context' | 'history' | 'settings';

export function PrepView() {
  const {
    connected,
    hydrated,
    backendState,
    transcripts,
    compiledBrief,
    meetingSummary,
    followUpDraft,
    meetings,
    selectedMeeting,
    setSelectedMeeting,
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
  const [contextText, setContextText] = useState('');
  const [tone, setTone] = useState<TonePreset>('conversational');
  const [profile, setProfile] = useState<MeetingProfile>('general');
  const [provider, setProvider] = useState<AIProvider>('gemini');
  const [ollamaModel, setOllamaModel] = useState('llama3.2');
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
  const [hasStoredKey, setHasStoredKey] = useState(false);
  const [hudOpacity, setHudOpacity] = useState(() => Number(localStorage.getItem('xavi:hudOpacity') || 0.62));
  const [hudFontSize, setHudFontSize] = useState(() => Number(localStorage.getItem('xavi:hudFontSize') || 14));
  const [displays, setDisplays] = useState<DisplayInfo[]>([]);
  const [selectedDisplay, setSelectedDisplay] = useState<number>(0);
  const [overlayState, setOverlayState] = useState<OverlayState>({
    isClickThrough: true,
    isContentProtected: true,
    isPrepProtected: false,
    isVisible: true,
  });

  // Hydrate form state ONCE when backend connects — never overwrite user edits on keystrokes
  const didHydrateRef = useRef(false);
  useEffect(() => {
    if (!hydrated || didHydrateRef.current) return;
    didHydrateRef.current = true;
    setMeetingTitle(backendState.meetingTitle);
    setRepoPath(backendState.repoPath);
    setTone(backendState.tone);
    setProfile(backendState.profile);
    setProvider(backendState.provider);
    setOllamaModel(backendState.ollamaModel);
    setDefaultMode(backendState.defaultMode);
    setAutoTriggerMode(backendState.autoTriggerMode);
    setIncludeMic(backendState.includeMic);
    setSkipFiller(backendState.skipFiller);
    setSpeakerDeviceIndex(backendState.speakerDeviceIndex);
    setMicDeviceIndex(backendState.micDeviceIndex);
    if (compiledBrief) setContextText(compiledBrief);
  }, [hydrated, backendState, compiledBrief]);

  // Only update contextText when a new brief is explicitly compiled/imported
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
    window.copilotAPI?.getDisplays().then((list) => {
      setDisplays(list || []);
      const primary = list?.find((d) => d.isPrimary) || list?.[0];
      if (primary) setSelectedDisplay(primary.id);
    });
    return window.copilotAPI?.onOverlayState(setOverlayState);
  }, []);

  useEffect(() => {
    if (tab === 'history' && connected) {
      send({ type: 'list_meetings', query: historyQuery });
    }
  }, [tab, connected, historyQuery, send]);

  const handleSaveSettings = () => {
    send({
      type: 'set_context',
      meetingTitle,
      context: contextText,
      tone,
      profile,
      provider,
      ollamaModel,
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

  const handleImportDoc = async () => {
    const doc = await window.copilotAPI?.importDocument();
    if (doc) {
      send({ type: 'import_document', name: doc.name, content: doc.content });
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
          send({ type: 'import_document', name: result.name, content: result.content });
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
    handleSaveSettings();
    send({ type: 'trigger_answer', question: testQuestion.trim(), mode });
  };

  const handleOpacityChange = (val: number) => {
    setHudOpacity(val);
    localStorage.setItem('xavi:hudOpacity', String(val));
  };

  const handleFontSizeChange = (val: number) => {
    setHudFontSize(val);
    localStorage.setItem('xavi:hudFontSize', String(val));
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

  return (
    <div className="prep-root">
      {/* Header */}
      <div className="prep-header">
        <div className="prep-title" style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
          <img
            src={xaviIcon}
            alt="Xavi logo"
            width={38}
            height={38}
            style={{
              borderRadius: 10,
              background: 'rgba(255, 255, 255, 0.94)',
              padding: 4,
              objectFit: 'contain',
            }}
          />
          <div>
            <h1>Xavi</h1>
            <p>Real-time AI meeting assistant — invisible overlay, live notes &amp; context-aware replies.</p>
          </div>
        </div>
        <div className="row">
          <span className={`status-pill ${connected ? 'connected' : ''}`}>
            {connected ? 'Connected' : 'Connecting...'}
          </span>
          <span className={`status-pill ${backendState.aiReady ? 'ready' : ''}`}>
            {backendState.provider === 'ollama'
              ? `Ollama (${backendState.ollamaModel})`
              : backendState.hasGeminiKey
              ? 'Gemini Ready'
              : 'Add API Key'}
          </span>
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

      {/* TAB: LIVE */}
      {tab === 'live' && (
        <>
          <div className="panel">
            <div className="panel-header">
              <input
                type="text"
                style={{ flex: 1, maxWidth: 340 }}
                placeholder="Meeting title (e.g. Weekly Sync, Client Demo)"
                value={meetingTitle}
                onChange={(e) => setMeetingTitle(e.target.value)}
              />
              <div className="row">
                {backendState.isListening && (
                  <div
                    title="Live audio signal"
                    style={{
                      width: 58,
                      height: 8,
                      borderRadius: 999,
                      background: '#1e293b',
                      overflow: 'hidden',
                    }}
                  >
                    <div
                      style={{
                        width: `${Math.round(audioLevel * 100)}%`,
                        height: '100%',
                        background: '#22c55e',
                        transition: 'width 120ms linear',
                      }}
                    />
                  </div>
                )}
                <button
                  className={`btn ${backendState.isListening ? 'btn-danger' : 'btn-success'}`}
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

            <div className="row">
              <input
                type="text"
                style={{ flex: 1 }}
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
                <div style={{ fontSize: 11, color: '#93c5fd', fontWeight: 600 }}>
                  {smooth.isRevealing ? `Streaming (${answer.source})...` : `Reply (${answer.source})`}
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
                <span>Live transcript will appear here once listening starts.</span>
              ) : (
                transcripts.map((t) => (
                  <div key={t.id}>
                    <strong style={{ color: t.speaker === 'You' ? '#60a5fa' : '#cbd5e1' }}>
                      {t.speaker || 'Them'}:
                    </strong>{' '}
                    {t.text}
                  </div>
                ))
              )}
            </div>
          </div>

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
                    exportMarkdown(meetingTitle || `xavi-notes-${new Date().toISOString().slice(0, 10)}`, meetingSummary)
                  }
                  disabled={!meetingSummary}
                >
                  Export .md
                </button>
              </div>
            </div>

            <textarea
              readOnly
              placeholder="Click 'Generate Summary' to save structured Key Takeaways, Decisions, Action Items, and Open Questions into History."
              value={meetingSummary}
              style={{ minHeight: 130 }}
            />

            {followUpDraft && (
              <div className="preview-box">
                <div className="panel-header">
                  <span style={{ fontSize: 11.5, color: '#93c5fd', fontWeight: 600 }}>
                    Follow-Up Message Draft
                  </span>
                  <button
                    className="btn"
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
          <div
            className="panel"
            onDragOver={(e) => {
              e.preventDefault();
              setIsDragOver(true);
            }}
            onDragLeave={() => setIsDragOver(false)}
            onDrop={handleDropContext}
            style={
              isDragOver
                ? { borderColor: '#3b82f6', background: 'rgba(37, 99, 235, 0.12)' }
                : undefined
            }
          >
            <div className="panel-header">
              <span className="panel-title">Meeting Brief &amp; Talking Points</span>
              <div className="row">
                <button className="btn" onClick={handlePickRepo} disabled={!connected}>
                  Add Folder
                </button>
                <button className="btn" onClick={handleImportDoc} disabled={!connected}>
                  Import File (.md/.txt)
                </button>
                <button className="btn btn-primary" onClick={handleSaveSettings} disabled={!connected}>
                  Save Context
                </button>
              </div>
            </div>
            <textarea
              placeholder="Paste your agenda, talking points, product facts, or drag & drop files/folders from File Explorer here. Xavi indexes everything locally to ground live replies."
              value={contextText}
              onChange={(e) => setContextText(e.target.value)}
              style={{ minHeight: 190 }}
            />
            <span style={{ fontSize: 12, color: '#94a3b8' }}>
              {statusLog || (repoPath ? `Indexed folder: ${repoPath}` : 'Drag & drop any file or folder here, or click Add Folder.')}
            </span>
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
            {statusLog && (
              <span style={{ fontSize: 12, color: '#94a3b8' }}>{statusLog}</span>
            )}
            <div className="row">
              <input
                type="text"
                style={{ flex: 1 }}
                placeholder="Optional GitHub PR # or URL (via gh CLI)"
                value={prRef}
                onChange={(e) => setPrRef(e.target.value)}
              />
              <button
                className="btn"
                onClick={() => prRef.trim() && send({ type: 'import_github_pr', prRef: prRef.trim(), repoPath })}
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
            <div style={{ fontSize: 13, color: '#94a3b8' }}>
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
                    <div style={{ fontSize: 13.5, fontWeight: 600, color: '#f1f5f9' }}>{m.title}</div>
                    <div style={{ fontSize: 11.5, color: '#94a3b8' }}>
                      {new Date(m.started_at).toLocaleString()} · {m.profile} · {m.turn_count} turns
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
            <div className="preview-box" style={{ marginTop: 8 }}>
              <div className="panel-header">
                <strong>{selectedMeeting.title}</strong>
                {selectedMeeting.summary_md && (
                  <button
                    className="btn"
                    onClick={() => exportMarkdown(selectedMeeting.title, selectedMeeting.summary_md)}
                  >
                    Export .md
                  </button>
                )}
              </div>
              {selectedMeeting.summary_md ? (
                <div style={{ whiteSpace: 'pre-wrap' }}>{selectedMeeting.summary_md}</div>
              ) : (
                <div style={{ color: '#94a3b8', fontSize: 12 }}>No summary saved for this call yet.</div>
              )}
              {selectedMeeting.utterances.length > 0 && (
                <div className="transcript-log" style={{ marginTop: 8 }}>
                  {selectedMeeting.utterances.map((u) => (
                    <div key={u.id}>
                      <strong style={{ color: u.speaker === 'You' ? '#60a5fa' : '#cbd5e1' }}>
                        {u.speaker}:
                      </strong>{' '}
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
            <div className="row">
              <label className="field-label">
                Provider
                <select value={provider} onChange={(e) => setProvider(e.target.value as AIProvider)}>
                  <option value="gemini">Gemini Flash (Cloud)</option>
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
              <label className="field-label">
                Meeting Type
                <select value={profile} onChange={(e) => setProfile(e.target.value as MeetingProfile)}>
                  <option value="general">General</option>
                  <option value="standup">Standup</option>
                  <option value="pr_review">Tech / PR Review</option>
                  <option value="client">Client / Pitch</option>
                  <option value="interview">Interview</option>
                </select>
              </label>
              <label className="field-label">
                Tone
                <select value={tone} onChange={(e) => setTone(e.target.value as TonePreset)}>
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
                  placeholder={hasStoredKey ? '•••••••••••••••• (enter new key to replace)' : 'Paste AI Studio API key'}
                  value={apiKeyInput}
                  onChange={(e) => setApiKeyInput(e.target.value)}
                />
              </label>
              <button className="btn" onClick={handleSaveApiKey}>
                Save Key
              </button>
            </div>
          </div>

          <div className="panel">
            <div className="panel-header">
              <span className="panel-title">Audio, Overlay &amp; Privacy</span>
              <button className="btn" onClick={() => send({ type: 'refresh_probes' })} disabled={!connected}>
                Refresh Devices
              </button>
            </div>

            <div className="row" style={{ gap: 16 }}>
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 12.5, cursor: 'pointer' }}>
                <input type="checkbox" checked={skipFiller} onChange={(e) => setSkipFiller(e.target.checked)} />
                Skip filler (&quot;yeah&quot;, &quot;got it&quot;)
              </label>
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 12.5, cursor: 'pointer' }}>
                <input type="checkbox" checked={includeMic} onChange={(e) => setIncludeMic(e.target.checked)} />
                Include my mic
              </label>
            </div>

            <div className="row">
              <select
                value={speakerDeviceIndex === null ? '' : String(speakerDeviceIndex)}
                onChange={(e) => setSpeakerDeviceIndex(e.target.value === '' ? null : Number(e.target.value))}
                aria-label="Speaker Device"
              >
                <option value="">Speakers: Default Output</option>
                {backendState.audioDevices.map((dev) => (
                  <option key={dev.index} value={dev.index}>{dev.name}</option>
                ))}
              </select>
              {includeMic && (
                <select
                  value={micDeviceIndex === null ? '' : String(micDeviceIndex)}
                  onChange={(e) => setMicDeviceIndex(e.target.value === '' ? null : Number(e.target.value))}
                  aria-label="Mic Device"
                >
                  <option value="">Mic: Default Input</option>
                  {backendState.micDevices.map((dev) => (
                    <option key={dev.index} value={dev.index}>{dev.name}</option>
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

            <div className="row" style={{ gap: 20 }}>
              <label className="field-label">
                Overlay Opacity ({Math.round(hudOpacity * 100)}%)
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
                Overlay Font Size ({hudFontSize}px)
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
              <button className="btn" onClick={() => window.copilotAPI?.setClickThrough(!overlayState.isClickThrough)}>
                {overlayState.isClickThrough ? 'Unlock Overlay' : 'Lock Overlay'}
              </button>
              <button className="btn" onClick={() => window.copilotAPI?.setContentProtection(!overlayState.isContentProtected)}>
                {overlayState.isContentProtected ? 'Overlay Share: Hidden' : 'Overlay Share: Visible'}
              </button>
              <button className="btn" onClick={() => window.copilotAPI?.setPrepProtection(!overlayState.isPrepProtected)}>
                {overlayState.isPrepProtected ? 'Control Window Share: Hidden' : 'Control Window Share: Visible'}
              </button>
              <button className="btn" onClick={() => window.copilotAPI?.toggleOverlayVisibility()}>
                Show / Hide Overlay
              </button>
            </div>

            <div className="shortcuts-grid">
              <div><kbd>Ctrl+Shift+H</kbd> Hide / Show overlay</div>
              <div><kbd>Ctrl+Shift+L</kbd> Lock / Unlock overlay</div>
              <div><kbd>Ctrl+Shift+Space</kbd> Fast reply</div>
              <div><kbd>Ctrl+Shift+D</kbd> Context reply</div>
              <div><kbd>Ctrl+Shift+S</kbd> Screen-aware reply</div>
              <div><kbd>Ctrl+Shift+R</kbd> Cancel &amp; reset</div>
              <div><kbd>Ctrl+Shift+Arrows</kbd> Nudge overlay</div>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
