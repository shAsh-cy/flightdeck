import { useEffect, useRef, useState, type RefObject } from "react";

const SUPPORTED = typeof IntersectionObserver !== "undefined";

/** True from the first time the element enters the viewport, or at once where that cannot be observed. */
export function useInView<T extends Element>(): [RefObject<T | null>, boolean] {
  const ref = useRef<T>(null);
  const [seen, setSeen] = useState(!SUPPORTED);
  useEffect(() => {
    const element = ref.current;
    if (element === null || seen) return;
    const observer = new IntersectionObserver((entries) => {
      if (entries.some((e) => e.isIntersecting)) setSeen(true);
    });
    observer.observe(element);
    return () => {
      observer.disconnect();
    };
  }, [seen]);
  return [ref, seen];
}
