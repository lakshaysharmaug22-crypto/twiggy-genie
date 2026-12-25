import { useEffect, useRef } from "react";

/** Does `work` every few seconds while `active`, and only while someone can see this tab. A forgotten tab must
 *  not keep a free database awake all night. */
export function useEvery(ms: number, active: boolean, work: () => void): void {
  const latest = useRef(work);
  latest.current = work;
  useEffect(() => {
    if (!active) return;
    const tick = setInterval(() => document.visibilityState === "visible" && latest.current(), ms);
    return () => clearInterval(tick);
  }, [ms, active]);
}
