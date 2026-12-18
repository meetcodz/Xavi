import { useEffect, useRef, useState } from 'react';

/** Reveals streamed LLM text smoothly word-by-word without chunk jumps. */
export function useSmoothText(targetText: string, isStreaming: boolean) {
  const [displayed, setDisplayed] = useState('');
  const targetRef = useRef(targetText);
  targetRef.current = targetText;

  useEffect(() => {
    if (!targetText) {
      setDisplayed('');
      return;
    }

    const timer = window.setInterval(() => {
      const target = targetRef.current;
      setDisplayed((prev) => {
        if (prev === target) return prev;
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

    return () => window.clearInterval(timer);
  }, [Boolean(targetText)]);

  return {
    text: displayed,
    isRevealing: isStreaming || displayed.length < targetText.length,
  };
}
