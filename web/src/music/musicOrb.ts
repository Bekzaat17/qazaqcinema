const { sin, cos, PI } = Math;
const tau = 2 * PI;

// Telegram plays audio outside the Mini App. Give the sphere a gentle,
// slightly varying pulse independent of the track, eight times per loop.
function pulse(phase: number) {
  return (.5 + .5 * cos(8 * phase + .55 * sin(2 * phase))) ** 3;
}

function renderer(ctx: CanvasRenderingContext2D, density: number) {
  const lines = Math.round(144 * density);
  const steps = Math.round(112 * density);
  const angles = Array.from({ length: steps }, (_, i) => {
    const a = tau * i / steps;
    return { a, x: cos(a), z: sin(a) };
  });
  const half = Math.round(106 * Math.min(3, window.devicePixelRatio || 1) * density);
  ctx.canvas.width = ctx.canvas.height = 2 * half;
  ctx.setTransform(half, 0, 0, half, half, half);
  ctx.globalCompositeOperation = "lighter";
  const colors = ctx.createLinearGradient(-.68, .45, .68, -.45);
  colors.addColorStop(0, "#575dff");
  colors.addColorStop(.27, "#9752ff");
  colors.addColorStop(.54, "#d395ff");
  colors.addColorStop(.79, "#ff489d");
  colors.addColorStop(1, "#ff92bc");

  return (p: number) => {
    const kick = pulse(p);
    const radius = .656 + .018 * sin(2 * p) + .017 * kick;
    const tilt = .36 + .26 * cos(2 * p);
    const ct = cos(tilt), st = sin(tilt);
    ctx.clearRect(-1, -1, 2, 2);
    ctx.save();
    ctx.rotate(-.39 + .22 * sin(p));
    ctx.strokeStyle = colors;
    for (let i = 0; i < lines; i++) {
      const u = (i + .5) / lines;
      const b = (u - .5) * PI, band = cos(b);
      const light = (.5 + .5 * cos(8 * PI * u + 1.7 * sin(p))) ** 3;
      const warp = .12 * sin(5 * b + 2 * p);
      const base = 1 + .04 * sin(4 * b + p);
      ctx.globalAlpha = Math.min(1, (.126 + .39 * light) * band ** .52 / density);
      ctx.lineWidth = i % 11 === 0 ? .007 : .0045;
      ctx.beginPath();
      for (const { a, x, z } of angles) {
        const lat = b + band * (.34 * sin(2 * a + p + 3 * b) + .19 * cos(3 * a - 2 * p - 2 * b) + warp);
        const r = radius * (base + (.068 + .016 * kick) * sin(3 * a + p + b) * band
          + .055 * cos(2 * a - 2 * p - 3 * b) * band);
        const ring = r * cos(lat), depth = ring * z, y = r * sin(lat);
        const scale = 1 / (1 - .16 * (depth * ct + y * st));
        ctx.lineTo(ring * x * scale, (y * ct - depth * st) * scale);
      }
      ctx.closePath();
      ctx.stroke();
    }
    ctx.restore();
  };
}

export function mountOrb(canvas: HTMLCanvasElement) {
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  const levels = [1, .75, .5];
  let level = navigator.hardwareConcurrency <= 4 ? 1 : 0;
  let draw = renderer(ctx, levels[level]);
  let phase = 0, previous = 0, frame = 0, slow = 0;
  const motion = matchMedia("(prefers-reduced-motion: no-preference)");
  let visible = false, paused = false;

  function animate(now: number) {
    frame = requestAnimationFrame(animate);
    const elapsed = previous ? now - previous : 0;
    // Cap redraws at 60 Hz, or 30 Hz on constrained devices.
    const interval = level ? 1000 / 30 : 1000 / 60;
    if (elapsed && elapsed < interval - 2) return;
    previous = now;
    phase = (phase + tau * Math.min(elapsed, 66) / 12000) % tau;
    const start = performance.now();
    draw(phase);
    if (level === levels.length - 1) return;
    // Ignore isolated stalls. Drop both geometry and resolution under sustained load.
    const late = elapsed > interval * 1.45 || performance.now() - start > interval * .55;
    slow = late ? slow + 1 : Math.max(0, slow - 1);
    if (slow >= 10) {
      draw = renderer(ctx!, levels[++level]);
      draw(phase);
      slow = 0;
    }
  }

  function sync() {
    cancelAnimationFrame(frame);
    previous = 0;
    if (!paused && visible && motion.matches && !document.hidden) frame = requestAnimationFrame(animate);
  }
  draw(phase);
  if (!("IntersectionObserver" in window)) return;
  const observer = new IntersectionObserver(([entry]) => {
    visible = entry.isIntersecting;
    sync();
  });
  observer.observe(canvas);
  document.addEventListener("visibilitychange", sync);
  motion.addEventListener?.("change", sync);
  return {
    pause(value: boolean) {
      paused = value;
      sync();
    },
    dispose() {
      cancelAnimationFrame(frame);
      observer.disconnect();
      document.removeEventListener("visibilitychange", sync);
      motion.removeEventListener?.("change", sync);
    },
  };
}
