import { useEffect, useState } from 'react';
import xaviIcon from '../../assets/xavi-icon.png';
import { OverlayState } from '../types';
import { useCopilotSocket } from '../wsClient';
import { useSmoothText } from '../useSmoothText';

export function OverlayView() {
  const { connected, backendState, transcripts, answer, answerHistory, send } = useCopilotSocket();
  const smooth = useSmoothText(answer.whatToSay, answer.isStreaming, answer.id);
  const [overlayState, setOverlayState] = useState<OverlayState>({
    isClickThrough: true,
    isContentProtected: true,
  });
  const [followUp, setFollowUp] = useState('');
  const [copiedReply, setCopiedReply] = useState(false);
  const [historyIdx, setHistoryIdx] = useState<number | null>(null);

  // Snap back to live reply whenever a new answer starts streaming
  useEffect(() => {
    setHistoryIdx(null);
  }, [answer.id]);

  const viewedAnswer =
    historyIdx !== null && answerHistory[historyIdx]
      ? answerHistory[historyIdx]
      : null;
  const displayText = viewedAnswer ? viewedAnswer.whatToSay : smooth.text;
  const displayHow = viewedAnswer ? viewedAnswer.howToSay : answer.howToSay;
  const displaySource = viewedAnswer ? viewedAnswer.source : answer.source;
  const displayCitations = viewedAnswer ? viewedAnswer.citations : answer.citations;
  const displayTtft = viewedAnswer ? viewedAnswer.ttftMs : answer.ttftMs;
  const isLiveRevealing = !viewedAnswer && smooth.isRevealing;

  // Sync adjustable glass opacity & font size from localStorage across windows
  useEffect(() => {
    const applyAppearance = () => {
      const opacity = localStorage.getItem('xavi:hudOpacity') || '0.62';
      const fontSize = localStorage.getItem('xavi:hudFontSize') || '14';
      document.documentElement.style.setProperty('--hud-opacity', opacity);
      document.documentElement.style.setProperty('--hud-font-size', `${fontSize}px`);
    };
    applyAppearance();
    window.addEventListener('storage', applyAppearance);
    return () => window.removeEventListener('storage', applyAppearance);
  }, []);

  useEffect(() => {
    window.copilotAPI?.getOverlayState().then(setOverlayState);
    const unsubState = window.copilotAPI?.onOverlayState(setOverlayState);
    const unsubTrigger = window.copilotAPI?.onTriggerAnswer(() => {
      send({ type: 'trigger_answer', mode: 'fast' });
    });
    const unsubDeep = window.copilotAPI?.onDeepAsk(() => {
      send({ type: 'trigger_answer', mode: 'context' });
    });
    const unsubScreen = window.copilotAPI?.onScreenAsk(async () => {
      const imageBase64 = await window.copilotAPI?.captureScreenBase64();
      send({ type: 'trigger_answer', mode: 'screen', imageBase64 });
    });
    const unsubReset = window.copilotAPI?.onReset(() => {
      send({ type: 'clear_transcript' });
    });
    return () => {
      unsubState?.();
      unsubTrigger?.();
      unsubDeep?.();
      unsubScreen?.();
      unsubReset?.();
    };
  }, [send]);

  const latest = transcripts.length > 0 ? transcripts[transcripts.length - 1] : null;
  const latestTranscript = latest
    ? `${latest.speaker ? `${latest.speaker}: ` : ''}${latest.text}`
    : '';

  const handleFollowUpSubmit = () => {
    if (!followUp.trim()) {
      send({ type: 'trigger_answer', mode: backendState.defaultMode });
      return;
    }
    send({
      type: 'trigger_answer',
      question: followUp.trim(),
      mode: backendState.defaultMode,
    });
    setFollowUp('');
  };

  return (
    <div className={`hud-shell ${overlayState.isClickThrough ? '' : 'unlocked'}`}>
      {/* Top Bar */}
      <div className="hud-topbar">
        <img
          src={xaviIcon}
          alt="Xavi"
          width={20}
          height={20}
          className="hud-logo"
        />
        {overlayState.isClickThrough ? (
          <div className="hud-prompt-text">
            {latestTranscript
              ? `"${latestTranscript}"`
              : 'Ask Xavi a follow-up about the meeting'}
          </div>
        ) : (
          <input
            className="hud-prompt-input"
            placeholder="Ask Xavi a follow-up about the meeting..."
            value={followUp}
            onChange={(e) => setFollowUp(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') handleFollowUpSubmit();
            }}
          />
        )}
        <button
          className="hud-return-key"
          title="Answer now (Ctrl+Shift+Space)"
          aria-label="Answer now"
          onClick={handleFollowUpSubmit}
        >
          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
            <polyline points="9 10 4 15 9 20" />
            <path d="M20 4v7a4 4 0 0 1-4 4H4" />
          </svg>
        </button>
      </div>

      {/* Main Transparent Answer Body */}
      <div className="hud-body">
        <div className="hud-pill-row">
          <div className="hud-live-ticker">
            {!connected
              ? 'Connecting to Xavi...'
              : backendState.isListening
              ? latestTranscript || 'Listening to meeting audio...'
              : 'Idle — start listening in Prep'}
          </div>
          <div className="hud-question-pill">
            {isLiveRevealing
              ? displaySource === 'context'
                ? 'Xavi · Context...'
                : displaySource === 'screen'
                ? 'Xavi · Screen...'
                : displaySource === 'general'
                ? 'Xavi · General...'
                : 'Thinking...'
              : displayText
              ? `Xavi · ${displaySource === 'context' ? 'Context' : displaySource === 'screen' ? 'Screen' : displaySource === 'general' ? 'General' : 'Fast'}${displayTtft ? ` · ${displayTtft}ms` : ''}`
              : 'What should I say?'}
          </div>
        </div>

        {displayHow && <div className="hud-how-cue">{displayHow}</div>}

        <div className="hud-answer-text">
          {displayText ||
            (answer.isStreaming
              ? ''
              : 'When the other person asks something, your natural spoken response grounded in your context will appear here.')}
          {isLiveRevealing && <span className="hud-caret" />}
        </div>

        {!isLiveRevealing && displayCitations.length > 0 && (
          <div className="hud-citations">
            {displayCitations.map((c) => (
              <span key={c} className="hud-citation-chip">
                {c}
              </span>
            ))}
          </div>
        )}
      </div>

      {/* Bottom Micro Toolbar */}
      <div className="hud-toolbar">
        <div className="hud-tool-group">
          <span
            className={`hud-icon-btn ${overlayState.isContentProtected ? 'active' : ''}`}
            title={
              overlayState.isContentProtected
                ? 'Hidden from screen share'
                : 'Visible in screen share'
            }
          >
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" />
            </svg>
          </span>
          <span
            className={`hud-icon-btn ${!overlayState.isClickThrough ? 'active' : ''}`}
            title={overlayState.isClickThrough ? 'Locked (Ctrl+Shift+L)' : 'Unlocked (Drag)'}
          >
            {overlayState.isClickThrough ? (
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <rect x="3" y="11" width="18" height="11" rx="2" ry="2" />
                <path d="M7 11V7a5 5 0 0 1 10 0v4" />
              </svg>
            ) : (
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <rect x="3" y="11" width="18" height="11" rx="2" ry="2" />
                <path d="M7 11V7a5 5 0 0 1 9.9-1" />
              </svg>
            )}
          </span>
        </div>

        <div className="hud-tool-group">
          <button
            className="hud-icon-btn"
            title="Analyze Screen + Question (Ctrl+Shift+S)"
            aria-label="Analyze Screen"
            onClick={async () => {
              const imageBase64 = await window.copilotAPI?.captureScreenBase64();
              send({ type: 'trigger_answer', mode: 'screen', imageBase64 });
            }}
          >
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <rect x="3" y="3" width="18" height="18" rx="2" ry="2" />
              <circle cx="8.5" cy="8.5" r="1.5" />
              <polyline points="21 15 16 10 5 21" />
            </svg>
          </button>
          <button
            className="hud-icon-btn"
            title="Open Xavi Control Window"
            aria-label="Open Xavi Control Window"
            onClick={() => window.copilotAPI?.focusPrepWindow()}
          >
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <rect x="3" y="3" width="7" height="7" />
              <rect x="14" y="3" width="7" height="7" />
              <rect x="14" y="14" width="7" height="7" />
              <rect x="3" y="14" width="7" height="7" />
            </svg>
          </button>
          <button
            className="hud-icon-btn"
            title="Hide Overlay (Ctrl+Shift+H)"
            aria-label="Hide Overlay"
            onClick={() => window.copilotAPI?.toggleOverlayVisibility()}
          >
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z" />
              <circle cx="12" cy="12" r="3" />
            </svg>
          </button>
          <span className="hud-divider" />
          <span
            className={`hud-icon-btn ${backendState.isListening ? 'listening waveform-active' : ''}`}
            title={backendState.isListening ? 'Listening to meeting audio' : 'Audio idle'}
          >
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round">
              <line x1="4" y1="10" x2="4" y2="14" />
              <line x1="8" y1="6" x2="8" y2="18" />
              <line x1="12" y1="3" x2="12" y2="21" />
              <line x1="16" y1="6" x2="16" y2="18" />
              <line x1="20" y1="10" x2="20" y2="14" />
            </svg>
          </span>
        </div>

        <div className="hud-tool-group">
          {answerHistory.length > 1 && (
            <div className="hud-stepper" title="Browse recent suggestions">
              <button
                className="hud-icon-btn"
                style={{ width: 18, height: 20 }}
                aria-label="Previous reply"
                onClick={() =>
                  setHistoryIdx((prev) => {
                    const cur = prev === null ? answerHistory.length - 1 : prev;
                    return Math.max(0, cur - 1);
                  })
                }
              >
                ‹
              </button>
              <span>
                {(historyIdx === null ? answerHistory.length : historyIdx + 1)}/{answerHistory.length}
              </span>
              <button
                className="hud-icon-btn"
                style={{ width: 18, height: 20 }}
                aria-label="Next reply"
                onClick={() =>
                  setHistoryIdx((prev) => {
                    if (prev === null || prev >= answerHistory.length - 1) return null;
                    return prev + 1;
                  })
                }
              >
                ›
              </button>
            </div>
          )}
          {displayText && !isLiveRevealing && (
            <>
              <button
                className="hud-icon-btn"
                style={{ width: 'auto', padding: '0 6px', fontSize: 11.5 }}
                onClick={() =>
                  send({
                    type: 'trigger_answer',
                    question: viewedAnswer ? viewedAnswer.question : answer.question,
                    mode: backendState.defaultMode,
                    concise: true,
                  })
                }
                title="Make reply shorter (1-2 sentences)"
              >
                Shorter
              </button>
              <button
                className="hud-icon-btn"
                style={{ width: 'auto', padding: '0 6px', fontSize: 11.5 }}
                onClick={async () => {
                  await navigator.clipboard.writeText(displayText);
                  setCopiedReply(true);
                  setTimeout(() => setCopiedReply(false), 1500);
                }}
                title="Copy reply"
              >
                {copiedReply ? 'Copied' : 'Copy'}
              </button>
            </>
          )}
          <button
            className="hud-icon-btn"
            style={{ width: 'auto', padding: '0 6px', fontSize: 11.5 }}
            onClick={() => send({ type: 'clear_transcript' })}
            title="Clear & reset (Ctrl+Shift+R)"
          >
            New
          </button>
          <span className="hud-keycap" title="Fast Reply (Ctrl+Shift+Space)">
            <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
              <polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2" />
            </svg>
          </span>
          <span className="hud-keycap" title="Context Reply (Ctrl+Shift+D)">
            D
          </span>
        </div>
      </div>
    </div>
  );
}
