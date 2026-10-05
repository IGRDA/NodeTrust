import { useEffect, useRef } from "react";

/**
 * Closes a `<details>` popover on an outside click or Escape. `<details>` keeps the popover
 * keyboard-operable without script; this only adds the dismissal a menu is expected to have.
 */
export function useDismiss<T extends HTMLDetailsElement>() {
  const ref = useRef<T>(null);
  useEffect(() => {
    const close = (event: Event) => {
      const element = ref.current;
      if (element === null || !element.open) return;
      if (event instanceof KeyboardEvent) {
        if (event.key !== "Escape") return;
        element.open = false;
        element.querySelector("summary")?.focus();
        return;
      }
      if (!element.contains(event.target as Node)) element.open = false;
    };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", close);
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", close);
    };
  }, []);
  return ref;
}
