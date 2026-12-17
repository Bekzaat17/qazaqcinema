import { useEffect, useRef, useState } from "react";
import { LockKeyhole, Play } from "../ui-kit/adapters/icons";
import "./wave.css";

export function WaveMotion({ paused, locked, onOpen }: {
  paused: boolean; locked: boolean; onOpen: () => void;
}) {
  const ref = useRef<HTMLButtonElement>(null);
  const [moving, setMoving] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (!el || paused || !("IntersectionObserver" in window)) return;
    const motion = matchMedia("(prefers-reduced-motion: no-preference)");
    let visible = false;
    const sync = () => setMoving(visible && !document.hidden && motion.matches);
    const observer = new IntersectionObserver(([entry]) => {
      visible = entry.isIntersecting;
      sync();
    });
    observer.observe(el);
    document.addEventListener("visibilitychange", sync);
    motion.addEventListener?.("change", sync);
    return () => {
      observer.disconnect();
      document.removeEventListener("visibilitychange", sync);
      motion.removeEventListener?.("change", sync);
    };
  }, [paused]);
  return (
    <button ref={ref} className="qm-hero" onClick={onOpen}>
      <span className="qm-silk" aria-hidden="true">
        <span className="qm-stream" style={{ animationPlayState: moving && !paused ? "running" : "paused" }}>
          <span />
        </span>
      </span>
      <span className="block text-[28px] font-extrabold leading-tight tracking-tight">Менің толқыным</span>
      <span className="mt-4 inline-flex min-h-11 items-center gap-2 rounded-full bg-white px-6 text-sm font-bold text-black">
        {locked ? <><LockKeyhole size={15} /> Жазылу</> : <><Play size={16} fill="currentColor" /> Бастау</>}
      </span>
    </button>
  );
}
