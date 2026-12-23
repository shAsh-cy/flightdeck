import { useEffect, useRef, type RefObject } from "react";

/**
 * Lets a group of flaps settle the first time it enters the viewport, or at once where
 * that cannot be observed. The attribute is set on the element rather than kept as state:
 * CSS is its only reader, and a render of every row would land on the first frames of the
 * animation. The group is rendered with data-flaps="wait".
 */
export function useSettle<T extends HTMLElement>(): RefObject<T | null> {
  const ref = useRef<T>(null);
  useEffect(() => {
    const element = ref.current;
    if (element === null) return;
    const settle = () => { element.dataset.flaps = "run"; };
    if (typeof IntersectionObserver === "undefined") {
      settle();
      return;
    }
    const observer = new IntersectionObserver((entries) => {
      if (!entries.some((e) => e.isIntersecting)) return;
      settle();
      observer.disconnect();
    });
    observer.observe(element);
    return () => {
      observer.disconnect();
    };
  }, []);
  return ref;
}
