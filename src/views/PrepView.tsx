import { useEffect, useState } from 'react';
import { AIProvider, AnswerMode, DisplayInfo, MeetingProfile, OverlayState, TonePreset } from '../types';
import { useCopilotSocket } from '../wsClient';
import { useSmoothText } from '../useSmoothText';

export function PrepView() {
  const {
    connected,
    backendState,
    transcripts,
    compiledBrief,
    meetingSummary,
    audioLevel,
    answer,
    statusLog,
    send,
  } = useCopilotSocket();
  const smooth = useSmoothText(answer.whatToSay, answer.isStreaming);
  const [copiedSummary, setCopiedSummary] = useState(false);

  const [repoPath, setRepoPath] = useState('');
  const [prRef, setPrRef] = useState('');
  const [contextText, setContextText] = useState('');
  const [tone, setTone] = useState<TonePreset>('conversational');
  const [profile, setProfile] = useState<MeetingProfile>('general');
  const [provider, setProvider] = useState<AIProvider>('gemini');
  const [ollamaModel, setOllamaModel] = useState('llama3.2');
  const [defaultMode, setDefaultMode] = useState<AnswerMode>('antigravity');
  const [includeMic, setIncludeMic] = useState(false);
  const [skipFiller, setSkipFiller] = useState(true);
  const [speakerDeviceIndex, setSpeakerDeviceIndex] = useState<number | null>(null);
  const [micDeviceIndex, setMicDeviceIndex] = useState<number | null>(null);
  const [testQuestion, setTestQuestion] = useState('');
  const [displays, setDisplays] = useState<DisplayInfo[]>([]);
  const [selectedDisplay, setSelectedDisplay] = useState<number>(0);
  const [overlayState, setOverlayState] = useState<OverlayState>({
    isClickThrough: true,
    isContentProtected: true,
    isVisible: true,
  });

  useEffect(() => {
    window.copilotAPI?.getOverlayState().then(setOverlayState);
    window.copilotAPI?.getDisplays().then((list) => {
      setDisplays(list || []);
      const primary = list?.find((d) => d.isPrimary) || list?.[0];
      if (primary) setSelectedDisplay(primary.id);
    });
    return window.copilotAPI?.onOverlayState(setOverlayState);
  }, []);

  useEffect(() => {
    if (backendState.repoPath && !repoPath) {
      setRepoPath(backendState.repoPath);
    }
    setTone(backendState.tone);
    setProfile(backendState.profile);
    setProvider(backendState.provider);
    setOllamaModel(backendState.ollamaModel);
    setDefaultMode(backendState.defaultMode);
    setIncludeMic(backendState.includeMic);
    setSkipFiller(backendState.skipFiller);
    setSpeakerDeviceIndex(backendState.speakerDeviceIndex);
    setMicDeviceIndex(backendState.micDeviceIndex);
  }, [
    backendState.repoPath,
    backendState.tone,
    backendState.profile,
    backendState.defaultMode,
    backendState.includeMic,
    backendState.skipFiller,
    backendState.speakerDeviceIndex,
    backendState.micDeviceIndex,
    repoPath,
  ]);

  useEffect(() => {
    if (compiledBrief) {
      setContextText(compiledBrief);
    }
  }, [compiledBrief]);

  const handlePickRepo = async () => {
    const dir = await window.copilotAPI?.selectDirectory();
    if (dir) {
      setRepoPath(dir);
    }
  };

  const handleCompileBrief = () => {
    send({
      type: 'compile_pr_brief',
      repoPath,
      extraNotes: contextText,
    });
  };

  const handleImportPR = () => {
    if (!prRef.trim()) return;
    send({
      type: 'import_github_pr',
      prRef: prRef.trim(),
      repoPath,
    });
  };

  const handleSaveContext = () => {
    send({
      type: 'set_context',
      context: contextText,
      tone,
      profile,
      provider,
      ollamaModel,
      repoPath,
      defaultMode,
      includeMic,
      skipFiller,
      speakerDeviceIndex,
      micDeviceIndex,
    });
  };

  const handleToggleListening = () => {
    if (backendState.isListening) {
      send({ type: 'stop_listening' });
    } else {
      handleSaveContext();
      send({ type: 'start_listening' });
    }
  };

  const handleTestQuestion = (mode: AnswerMode) => {
    if (!testQuestion.trim()) return;
    handleSaveContext();
    send({
      type: 'trigger_answer',
      question: testQuestion.trim(),
      mode,
    });
  };

  const handleCopySummary = async () => {
    if (!meetingSummary) return;
    await navigator.clipboard.writeText(meetingSummary);
    setCopiedSummary(true);
    setTimeout(() => setCopiedSummary(false), 1800);
  };

  const handleExportMarkdown = () => {
    if (!meetingSummary) return;
    const blob = new Blob([meetingSummary], { type: 'text/markdown;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `xavi-meeting-notes-${new Date().toISOString().slice(0, 10)}.md`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="prep-root">
      <div className="prep-header">
        <div className="prep-title" style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
          <img
            src="./xavi-icon.png"
            alt="Xavi logo"
            width={38}
            height={38}
            style={{
              borderRadius: 10,
              background: 'rgba(255, 255, 255, 0.92)',
              padding: 4,
              objectFit: 'contain',
            }}
          />
          <div>
            <h1>Xavi</h1>
            <p>
              Real-time AI meeting assistant with an invisible glass overlay and context-aware talking points.
            </p>
          </div>
        </div>
        <div className="row">
          <span className={`status-pill ${connected ? 'connected' : ''}`}>
            {connected ? 'Sidecar Online' : 'Sidecar Offline'}
          </span>
          <span className={`status-pill ${backendState.hasAntigravity ? 'antigravity' : ''}`}>
            {backendState.hasAntigravity ? 'PR Code Engine Ready' : 'Missing GEMINI_API_KEY'}
          </span>
        </div>
      </div>

      <div className="panel">
        <div className="panel-header">
          <span className="panel-title">1. PR &amp; Codebase Context</span>
          <div className="row">
            <button className="btn" onClick={handlePickRepo}>
              Browse Repo
            </button>
            <button
              className="btn btn-primary"
              onClick={handleCompileBrief}
              disabled={!connected}
            >
              Compile PR Brief
            </button>
          </div>
        </div>

        <div className="row">
          <input
            type="text"
            style={{ flex: 1, minWidth: 220 }}
            placeholder="Local Git repo / PR workspace path"
            value={repoPath}
            onChange={(e) => setRepoPath(e.target.value)}
          />
          <select
            value={defaultMode}
            onChange={(e) => setDefaultMode(e.target.value as AnswerMode)}
            aria-label="Default AI Engine"
          >
            <option value="antigravity">Engine: Code + PR Aware</option>
            <option value="fast">Engine: Fast General (&lt;1s)</option>
          </select>
          <select
            value={provider}
            onChange={(e) => setProvider(e.target.value as AIProvider)}
            aria-label="AI Provider"
          >
            <option value="gemini">AI: Gemini Flash (Cloud)</option>
            <option value="ollama">AI: Ollama (Local / Offline)</option>
          </select>
          {provider === 'ollama' && (
            <input
              type="text"
              style={{ width: 150 }}
              list="ollama-models-list"
              value={ollamaModel}
              onChange={(e) => setOllamaModel(e.target.value)}
              placeholder="llama3.2"
              aria-label="Ollama Model"
            />
          )}
          <datalist id="ollama-models-list">
            {backendState.ollamaModels.map((m) => (
              <option key={m} value={m} />
            ))}
          </datalist>
          <select
            value={profile}
            onChange={(e) => setProfile(e.target.value as MeetingProfile)}
            aria-label="Meeting Profile"
          >
            <option value="general">Meeting: General</option>
            <option value="standup">Meeting: Standup</option>
            <option value="pr_review">Meeting: Tech / PR Review</option>
            <option value="client">Meeting: Client / Pitch</option>
            <option value="interview">Meeting: Interview</option>
          </select>
          <select
            value={tone}
            onChange={(e) => setTone(e.target.value as TonePreset)}
            aria-label="Response Tone"
          >
            <option value="conversational">Tone: Natural</option>
            <option value="confident">Tone: Direct</option>
            <option value="technical">Tone: Technical</option>
            <option value="collaborative">Tone: Collaborative</option>
          </select>
        </div>

        <div className="row">
          <input
            type="text"
            style={{ flex: 1 }}
            placeholder="Optional: GitHub PR # or URL (imports title, body & review comments via gh CLI)"
            value={prRef}
            onChange={(e) => setPrRef(e.target.value)}
          />
          <button className="btn" onClick={handleImportPR} disabled={!connected || !prRef.trim()}>
            Import GitHub PR
          </button>
        </div>

        <textarea
          placeholder="Paste your PR description, decisions, or notes — or click 'Compile PR Brief' above to auto-summarize your active repo."
          value={contextText}
          onChange={(e) => setContextText(e.target.value)}
        />

        <div className="row" style={{ justifyContent: 'space-between' }}>
          <span style={{ fontSize: 12, color: '#94a3b8' }}>
            {statusLog || 'Ready.'}
          </span>
          <button className="btn" onClick={handleSaveContext} disabled={!connected}>
            Save Context &amp; Settings
          </button>
        </div>
      </div>

      <div className="panel">
        <div className="panel-header">
          <span className="panel-title">2. Audio, Overlay &amp; Display Controls</span>
          <div className="row">
            {backendState.isListening && (
              <div
                title="Live audio signal"
                style={{
                  width: 54,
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
              Clear
            </button>
          </div>
        </div>

        <div className="row" style={{ gap: 16 }}>
          <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 12.5, cursor: 'pointer' }}>
            <input
              type="checkbox"
              checked={skipFiller}
              onChange={(e) => setSkipFiller(e.target.checked)}
            />
            Skip small-talk (&quot;yeah&quot;, &quot;got it&quot;)
          </label>
          <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 12.5, cursor: 'pointer' }}>
            <input
              type="checkbox"
              checked={includeMic}
              onChange={(e) => setIncludeMic(e.target.checked)}
            />
            Include my mic (so Xavi knows what I said)
          </label>
          {backendState.audioDevices.length > 0 && (
            <select
              value={speakerDeviceIndex === null ? '' : String(speakerDeviceIndex)}
              onChange={(e) =>
                setSpeakerDeviceIndex(e.target.value === '' ? null : Number(e.target.value))
              }
              aria-label="Speaker Loopback Device"
            >
              <option value="">Audio: Default Speakers</option>
              {backendState.audioDevices.map((dev) => (
                <option key={dev.index} value={dev.index}>
                  {dev.name}
                </option>
              ))}
            </select>
          )}
          {includeMic && backendState.micDevices.length > 0 && (
            <select
              value={micDeviceIndex === null ? '' : String(micDeviceIndex)}
              onChange={(e) =>
                setMicDeviceIndex(e.target.value === '' ? null : Number(e.target.value))
              }
              aria-label="Microphone Device"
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
              aria-label="Overlay Monitor"
            >
              {displays.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.label} ({d.width}x{d.height}){d.isPrimary ? ' - Primary' : ''}
                </option>
              ))}
            </select>
          )}
        </div>

        <div className="row">
          <button
            className="btn"
            onClick={() =>
              window.copilotAPI?.setClickThrough(!overlayState.isClickThrough)
            }
          >
            {overlayState.isClickThrough ? 'Unlock Overlay (Move/Type)' : 'Lock Overlay (Click-Through)'}
          </button>
          <button
            className="btn"
            onClick={() =>
              window.copilotAPI?.setContentProtection(!overlayState.isContentProtected)
            }
          >
            {overlayState.isContentProtected
              ? 'Screen Share: Hidden'
              : 'Screen Share: Visible'}
          </button>
          <button
            className="btn"
            onClick={() => window.copilotAPI?.toggleOverlayVisibility()}
          >
            Show / Hide Overlay
          </button>
        </div>

        <div className="shortcuts-grid">
          <div><kbd>Ctrl+Shift+H</kbd> Hide / Show overlay</div>
          <div><kbd>Ctrl+Shift+L</kbd> Lock / Unlock overlay</div>
          <div><kbd>Ctrl+Shift+Space</kbd> Fast reply</div>
          <div><kbd>Ctrl+Shift+D</kbd> Code + PR reply</div>
          <div><kbd>Ctrl+Shift+S</kbd> Screen-aware reply</div>
          <div><kbd>Ctrl+Shift+R</kbd> Cancel &amp; reset</div>
          <div><kbd>Ctrl+Shift+Arrows</kbd> Nudge overlay</div>
        </div>
      </div>

      <div className="panel">
        <div className="panel-header">
          <span className="panel-title">3. Test Xavi</span>
        </div>
        <div className="row">
          <input
            type="text"
            style={{ flex: 1 }}
            placeholder="Simulate a question about your PR or codebase..."
            value={testQuestion}
            onChange={(e) => setTestQuestion(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') handleTestQuestion(defaultMode);
            }}
          />
          <button
            className="btn btn-primary"
            onClick={() => handleTestQuestion('antigravity')}
            disabled={!connected}
          >
            Ask Xavi (PR)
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
              {smooth.isRevealing
                ? `Streaming (${answer.source})...`
                : `Output (${answer.source})`}
              {answer.howToSay ? ` — ${answer.howToSay}` : ''}
            </div>
            <div>
              {smooth.text || 'Waiting for first token...'}
              {smooth.isRevealing && <span className="hud-caret" />}
            </div>
          </div>
        )}
      </div>

      <div className="panel">
        <div className="panel-header">
          <span className="panel-title">4. Meeting Notes &amp; Post-Meeting Summary</span>
          <div className="row">
            <button
              className="btn btn-primary"
              onClick={() => send({ type: 'generate_summary' })}
              disabled={!connected}
            >
              Generate Notes &amp; Summary
            </button>
            <button
              className="btn"
              onClick={handleCopySummary}
              disabled={!meetingSummary}
            >
              {copiedSummary ? 'Copied' : 'Copy'}
            </button>
            <button
              className="btn"
              onClick={handleExportMarkdown}
              disabled={!meetingSummary}
            >
              Export .md
            </button>
          </div>
        </div>

        {transcripts.length > 0 && (
          <div
            style={{
              maxHeight: 110,
              overflowY: 'auto',
              fontSize: 12,
              color: '#94a3b8',
              background: '#0b1120',
              border: '1px solid #1e293b',
              borderRadius: 8,
              padding: '8px 10px',
              display: 'flex',
              flexDirection: 'column',
              gap: 4,
            }}
          >
            {transcripts.map((t) => (
              <div key={t.id}>
                <strong style={{ color: t.speaker === 'You' ? '#60a5fa' : '#cbd5e1' }}>
                  {t.speaker || 'Them'}:
                </strong>{' '}
                {t.text}
              </div>
            ))}
          </div>
        )}

        <textarea
          readOnly
          placeholder="Click 'Generate Notes & Summary' during or after a call to produce structured Key Takeaways, Decisions, Action Items, and Open Questions."
          value={meetingSummary}
          style={{ minHeight: 140 }}
        />
      </div>
    </div>
  );
}
