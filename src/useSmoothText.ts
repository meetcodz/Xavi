import { useEffect, useRef, useState } from 'react';

function prefersReducedMotion(): boolean {
  if (typeof window === 'undefined' || !window.matchMedia) return false;
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
}

/** Reveals streamed LLM text smoothly word-by-word and stops its timer once caught up. */
export function useSmoothText(targetText: string, isStreaming: boolean, resetKey: number) {
  const [displayed, setDisplayed] = useState('');
  const targetRef = useRef(targetText);
  const timerRef = useRef<number | null>(null);
  targetRef.current = targetText;

  // Reset immediately on new reply
  useEffect(() => {
    setDisplayed(prefersReducedMotion() ? targetRef.current : '');
  }, [resetKey]);

  // Run interval only while displayed lags behind targetText
  useEffect(() => {
    if (!targetText) {
      setDisplayed('');
      if (timerRef.current !== null) {
        window.clearInterval(timerRef.current);
        timerRef.current = null;
      }
      return;
    }

    if (prefersReducedMotion()) {
      setDisplayed(targetText);
      return;
    }

    if (displayed === targetText) {
      if (timerRef.current !== null) {
        window.clearInterval(timerRef.current);
        timerRef.current = null;
      }
      return;
    }

    if (timerRef.current !== null) return;

    timerRef.current = window.setInterval(() => {
      const target = targetRef.current;
      setDisplayed((prev) => {
        if (prev === target) {
          if (timerRef.current !== null) {
            window.clearInterval(timerRef.current);
            timerRef.current = null;
          }
          return prev;
        }
        if (!target.startsWith(prev)) return target;

        const remaining = target.length - prev.length;
        const wordsPerTick = remaining > 140 ? 2 : 1;
        let nextIdx = prev.length;
        for (let w = 0; w < wordsPerTick; w++) {
          const spaceIdx = target.indexOf(' ', nextIdx + 1);
          if (spaceIdx === -1) {
            nextIdx = target.length;
            break;
          }
          nextIdx = spaceIdx + 1;
        }
        return target.slice(0, nextIdx);
      });
    }, 24);
  }, [targetText, displayed]);

  useEffect(() => {
    return () => {
      if (timerRef.current !== null) {
        window.clearInterval(timerRef.current);
        timerRef.current = null;
      }
    };
  }, []);

  return {
    text: displayed,
    isRevealing: isStreaming || displayed.length < targetText.length,
  };
}
