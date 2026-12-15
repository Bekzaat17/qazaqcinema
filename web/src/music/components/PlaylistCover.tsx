// Обложка плейлиста: градиент из названия и нота. `icon` — для готовых подборок.

import { ListMusic, type LucideIcon } from "../../ui-kit/adapters/icons";

import { coverGradient } from "../format";

const palettes: Record<string, [string, string]> = {
  "VIP Қазақ": ["#f3b957", "#48230f"],
  "Top Hip-Hop": ["#fa5737", "#421342"],
  "Қазақша": ["#2adfc0", "#09386b"],
  "Шетелдік хиттер": ["#578bff", "#321274"],
  "Рэп": ["#acafbb", "#111827"],
  "Qazaq Rap": ["#c3df41", "#18362f"],
  "Той хиттері": ["#ff9951", "#ae1b54"],
  "Түнгі қала": ["#7965ff", "#09143a"],
  "Махаббат": ["#ff6695", "#711244"],
  "Dance Party": ["#f04fea", "#3e19ac"],
  "K-Pop": ["#ff93de", "#512169"],
  "Сағыныш": ["#eeaa79", "#5b344c"],
};

export default function PlaylistCover({ seed, Icon = ListMusic, className = "h-full w-full" }: { seed: string; Icon?: LucideIcon; className?: string }) {
  const palette = Icon !== ListMusic && Object.hasOwn(palettes, seed) && palettes[seed];
  if (palette) {
    const [light, dark] = palette;
    return (
      <div className={`${className} relative isolate grid place-items-center overflow-hidden text-white`}
        style={{ background: `linear-gradient(135deg, ${light}, ${dark} 85%)` }}>
        <div className="absolute -right-[36%] -bottom-[32%] -z-10 aspect-square w-[137%] rounded-full opacity-75"
          style={{ background: `repeating-radial-gradient(circle, transparent 0 5px, #ffffff26 6px 7px), conic-gradient(${dark}, ${light}, ${dark}, ${light}, ${dark})` }} />
        <span className="absolute top-[12%] left-[12%] text-[9px] font-black tracking-[0.18em]">QAZAQ MUSIC</span>
        <div className="grid aspect-square w-[44%] translate-x-[39%] translate-y-[30%] place-items-center rounded-full border border-white/30 shadow-lg"
          style={{ background: dark }}>
          <Icon className="h-1/2 w-1/2" strokeWidth={1.8} />
        </div>
      </div>
    );
  }
  return (
    <div style={{ background: coverGradient(seed) }} className={`${className} flex items-center justify-center`}>
      <Icon size={34} className="text-white/85" />
    </div>
  );
}
