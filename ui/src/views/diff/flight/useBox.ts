import { useEffect, useState, useSyncExternalStore, type RefObject } from "react";

export interface Size {
  width: number;
  height: number;
}

/** Used until the first measurement, and where the browser cannot measure (tests). */
const FALLBACK: Size = { width: 900, height: 300 };

/** The content size of an element, kept up to date. */
export function useBox(ref: RefObject<HTMLElement | null>): Size {
  const [size, setSize] = useState(FALLBACK);
  useEffect(() => {
    const element = ref.current;
    if (element === null || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => {
      setSize({ width: element.clientWidth, height: element.clientHeight });
    });
    observer.observe(element);
    return () => { observer.disconnect(); };
  }, [ref]);
  return size;
}

function subscribe(onChange: () => void): () => void {
  const observer = new MutationObserver(onChange);
  observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  return () => { observer.disconnect(); };
}

/** The theme set on the page. A canvas has to be drawn again when it changes. */
export function useThemeName(): string {
  return useSyncExternalStore(subscribe, () => document.documentElement.dataset.theme ?? "");
}
