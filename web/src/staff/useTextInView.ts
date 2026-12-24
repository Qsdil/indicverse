import { useCallback, useLayoutEffect, useRef } from "react";

/** The space above the text after a scroll, so that the title stays visible. See StaffPages.css. */
const TITLE_SPACE = 64;
/** The height of the first line of the text. */
const FIRST_LINE = 44;

/**
 * Tell if the user can see the text of an item, so that a key cannot decide on a hidden text.
 *
 * A text that is taller than the window is in the view after its start was on the screen.
 */
export function useTextInView(itemId: string | undefined) {
  const text = useRef<HTMLDivElement>(null);
  const startSeen = useRef(false);

  const check = useCallback((): boolean => {
    if (!text.current) return false;
    const { top, bottom, height } = text.current.getBoundingClientRect();
    const view = window.innerHeight;
    // A scroll can stop at a part of a pixel.
    const below = top >= -1;
    if (below && top + Math.min(height, FIRST_LINE) <= view + 1) startSeen.current = true;
    if (height > view - TITLE_SPACE) return startSeen.current;
    return below && bottom <= view + 1;
  }, []);

  // A layout effect adds the listener before the text shows, so that the page sees the first scroll.
  useLayoutEffect(() => {
    startSeen.current = false;
    check();
    window.addEventListener("scroll", check, { passive: true });
    window.addEventListener("resize", check);
    return () => {
      window.removeEventListener("scroll", check);
      window.removeEventListener("resize", check);
    };
  }, [itemId, check]);

  const show = useCallback(() => text.current?.scrollIntoView({ block: "start" }), []);

  return { text, check, show };
}
