import { useEffect, useRef, type ReactNode } from "react";
import "./wave.css";

// One observer per home screen. CSS handles every frame, including the pause.
export function WaveMotion({ paused, children }: { paused: boolean; children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el || paused || !("IntersectionObserver" in window)) return;
    let visible = false;
    const sync = () => el.toggleAttribute("data-moving", visible && !document.hidden);
    const observer = new IntersectionObserver(([entry]) => {
      visible = entry.isIntersecting;
      sync();
    });
    // The recommendation list can extend several screens below the card.
    observer.observe(el.querySelector(".qm-card") ?? el);
    document.addEventListener("visibilitychange", sync);
    return () => {
      observer.disconnect();
      document.removeEventListener("visibilitychange", sync);
      el.removeAttribute("data-moving");
    };
  }, [paused]);
  return <div className="qm-motion" ref={ref}>{children}</div>;
}

export function Equalizer() {
  return <span aria-hidden="true" className="qm-bars"><i /><i /><i /><i /><i /></span>;
}

export function Ribbon() {
  return (
    <svg aria-hidden="true" className="qm-ribbon" viewBox="0 0 240 128" fill="none" stroke="#ffd3ff">
      {Array.from({ length: 10 }, (_, i) =>
        <path key={i} d={`M0 67 C65 ${67 - i * 8} 93 ${113 + i} 150 ${60 + i * 5} S218 ${12 + i * 3} 250 ${34 + i * 3}`} />)}
    </svg>
  );
}
