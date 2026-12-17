import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { LockKeyhole, Play } from "../ui-kit/adapters/icons";
import "./wave.css";

// Draw one periodic ribbon once. The following tiles are exact copies, so the
// compositor can scroll the whole surface without repainting or a visible seam.
function drawSilk(canvas: HTMLCanvasElement) {
  const ctx = canvas.getContext("2d");
  if (!ctx) return false;
  const width = canvas.width / 3;
  const height = canvas.height;
  ctx.clearRect(0, 0, canvas.width, height);
  const gradient = ctx.createLinearGradient(0, 0, width, 0);
  gradient.addColorStop(0, "#9752ff");
  gradient.addColorStop(.23, "#753afb");
  gradient.addColorStop(.48, "#d352f5");
  gradient.addColorStop(.75, "#ff579e");
  gradient.addColorStop(1, "#9752ff");
  ctx.strokeStyle = gradient;
  ctx.globalCompositeOperation = "lighter";
  const tau = Math.PI * 2;
  for (let i = 0; i < 360; i++) {
    const t = i / 359;
    const twist = (t - .5) * 1.12;
    const fine = Math.sin(i * 31.37);
    const amplitude = .213 + .061 * Math.cos(t * tau) + fine * .014;
    ctx.globalAlpha = .108 + .105 * Math.cos(t * tau * 3) ** 8;
    ctx.lineWidth = i % 9 === 0 ? 2.6 : 1.5;
    ctx.beginPath();
    for (let x = -4; x <= width + 4; x += 4) {
      const angle = tau * x / width;
      const y = .5 + amplitude * Math.sin(angle + twist)
        + .036 * Math.sin(2 * angle - twist * 1.5) + .025 * Math.cos(tau * t + angle);
      ctx.lineTo(x, y * height);
    }
    ctx.stroke();
  }
  ctx.globalAlpha = 1;
  ctx.globalCompositeOperation = "source-over";
  ctx.clearRect(width, 0, width, height);
  for (const offset of [width, width * 2]) {
    ctx.drawImage(canvas, 0, 0, width, height, offset, 0, width, height);
  }
  return true;
}

function Silk({ running }: { running: boolean }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  useLayoutEffect(() => {
    const el = canvas.current;
    if (el && drawSilk(el)) el.hidden = false;
  }, []);
  return <canvas ref={canvas} aria-hidden="true" width={2160} height={352} hidden
    style={{ animationPlayState: running ? "running" : "paused" }} />;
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
      <span className="qm-silk"><Silk running={moving && !paused} /></span>
      <span className="block text-[28px] font-extrabold leading-tight tracking-tight">Менің толқыным</span>
      <span className="mt-4 inline-flex min-h-11 items-center gap-2 rounded-full bg-white px-6 text-sm font-bold text-black">
        {locked ? <><LockKeyhole size={15} /> Жазылу</> : <><Play size={16} fill="currentColor" /> Бастау</>}
      </span>
    </button>
  );
}
