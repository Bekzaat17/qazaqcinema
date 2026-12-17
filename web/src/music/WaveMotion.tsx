import { useEffect, useRef, useState } from "react";
import { LockKeyhole, Play } from "../ui-kit/adapters/icons";
import "./wave.css";

// Four keyframes for each silk ribbon. Its two contours share fixed endpoints,
// while the peak and trough move out of phase. No frame loop or React redraws.
const shapes = [
  [27, 118, 46, 20], [68, 93, 39, 10], [42, 67, 55, 7], [12, 95, 59, 39],
];
function ribbon([left, trough, mid, peak]: number[], offset: number) {
  return `M0 50 C60 ${left} 85 ${trough} 150 ${mid} S242 ${peak} 300 49
    C242 ${peak + offset} 215 ${2 * mid - trough + offset} 150 ${mid + 3}
    C85 ${trough - offset} 60 ${left - offset} 0 50 Z`;
}

function Silk() {
  return (
    <svg viewBox="0 0 300 100" fill="none" preserveAspectRatio="none" aria-hidden="true">
      <defs>
        <linearGradient id="qm-light">
          <stop stopColor="#9271ff" stopOpacity=".1" />
          <stop offset=".42" stopColor="#d3b2ff" stopOpacity=".85" />
          <stop offset=".7" stopColor="#ffb3e8" />
          <stop offset="1" stopColor="#fe78cc" stopOpacity=".1" />
        </linearGradient>
      </defs>
      {[0, 1, 2].map(i => {
        const paths = shapes.map((_, j) => ribbon(shapes[(j + i) % shapes.length], 13 + i * 6));
        return (
          <path key={i} d={paths[0]} fill="url(#qm-light)" stroke="url(#qm-light)" strokeWidth=".35" opacity=".35">
            <animate attributeName="d" values={[...paths, paths[0]].join(";")} dur={11 + i * 3 + "s"}
              repeatCount="indefinite" calcMode="spline" keySplines={Array(4).fill(".42 0 .58 1").join(";")} />
          </path>
        );
      })}
    </svg>
  );
}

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
      <span className="qm-silk">{moving && !paused && <Silk />}</span>
      <span className="block text-[28px] font-extrabold leading-tight tracking-tight">Менің толқыным</span>
      <span className="mt-4 inline-flex min-h-11 items-center gap-2 rounded-full bg-white px-6 text-sm font-bold text-black">
        {locked ? <><LockKeyhole size={15} /> Жазылу</> : <><Play size={16} fill="currentColor" /> Бастау</>}
      </span>
    </button>
  );
}
