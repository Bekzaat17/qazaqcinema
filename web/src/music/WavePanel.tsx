import { useEffect, useRef, useState } from "react";
import { ChevronDown, Heart, LockKeyhole, MoreHorizontal, Radio, Send, SkipForward, SlidersHorizontal } from "../ui-kit/adapters/icons";
import { ApiError } from "../lib/api";
import { type Wave, type WaveAction, type Station, type Track, musicApi, waveRequest } from "./api";
import { useLibrary } from "./useLibrary";
import { Equalizer, Ribbon } from "./WaveMotion";
import Cover from "./components/Cover";

const base: Station = { mode: "mix", seeds: [], genre: "", discovery: 40, daily: false };
const modes = { mix: "Аралас", familiar: "Сүйіктілер", discover: "Жаңалықтар" };
const genres: Record<string, string> = {
  rap: "Рэп", kz_rap: "Qazaq Rap", hip_hop: "Hip-Hop", k_pop: "K-Pop",
};
const bonus: Record<string, string> = {
  qazaq: "Қазақша", global: "Әлемдік хиттер", toi: "Той", dance: "Би",
  night: "Түнгі қала", love: "Махаббат", nostalgia: "Сағыныш",
};
const chip = "inline-flex items-center gap-1 rounded-full bg-white/10 px-3 py-2 text-xs font-semibold text-white aria-pressed:bg-white aria-pressed:text-purple-950 disabled:opacity-50";

export function LockedWave({ onOpen }: { onOpen: () => void }) {
  return (
    <section className="mx-4 mt-2">
      <button onClick={onOpen} className="qm-card w-full text-left">
        <span aria-hidden="true" className="qm-record qm-preview-disc" />
        <span className="flex items-center gap-2 text-lg font-extrabold">
          Менің толқыным <LockKeyhole className="text-white/70" size={15} />
        </span>
        <span className="mt-1 block text-[13px] text-white/75">Талғамыңызға сай әндер</span>
        <span className="mt-4 inline-block rounded-full bg-white px-4 py-2.5 text-[13px] font-semibold text-violet-950">
          QazaqCinema-ға жазылу
        </span>
      </button>
    </section>
  );
}

interface Props {
  seed: number[];
  onStarted: () => void;
  busy: boolean;
  onSend: (tracks: Track[]) => void;
  onMore: (track: Track) => void;
  onDenied: () => void;
  onToast: (text: string) => void;
}

export default function WavePanel({ seed, onStarted, busy, onSend, onMore, onDenied, onToast }: Props) {
  const [wave, setWave] = useState<Wave | null>(null);
  const [loading, setLoading] = useState(false);
  const [settings, setSettings] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [options, setOptions] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const [stats, setStats] = useState(false);
  const [failed, setFailed] = useState(false);
  const active = useRef(false);
  const library = useLibrary();
  const top = wave?.tracks[0];
  const station = wave?.station ?? base;
  async function run(action: WaveAction, data: Parameters<typeof waveRequest>[1] = {}) {
    if (active.current) return;
    active.current = true;
    setLoading(true);
    try {
      const value = await waveRequest(action, data);
      setWave(value);
      if (seed.length && action === "configure") onStarted();
      setOptions(false);
      setFailed(false);
      setConfirm(false);
      setStats(action === "stats");
      if (action === "save") onToast("Толқын сақталды");
      if (action === "reset") onToast("Ұсыныстар жаңартылды");
      if (action === "restore" || action === "daily") setSettings(false);
    } catch (error) {
      if (error instanceof ApiError && error.status === 403) onDenied();
      else {
        setFailed(true);
        onToast("Толқынды жаңарту мүмкін болмады");
      }
    } finally {
      active.current = false;
      setLoading(false);
    }
  }

  useEffect(() => {
    if (seed.length) void run("configure", { station: { ...base, seeds: seed } });
    else void run("open");
  }, []);

  function configure(patch: Partial<Station>) {
    void run("configure", { station: { ...station, daily: false, ...patch } });
  }
  function feedback(action: WaveAction) {
    if (top) void run(action, { track_id: top.id });
  }
  function play(track: Track) {
    onSend([track]);
    void waveRequest("request", { track_id: track.id }).catch(() => {});
  }
  async function favorite(track: Track) {
    if (library.has(track.id)) { library.toggle(track.id); return; }
    try {
      await musicApi.save(track.id);
      library.markSaved(track.id);
      void waveRequest("favorite", { track_id: track.id }).catch(() => {});
    } catch { onToast("Ән сақталмады"); }
  }

  return (
    <section aria-label="Менің толқыным" className="mx-4 mt-2">
      <div className="qm-card qm-personal">
        <Ribbon />
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2"><Equalizer /><h1 className="text-lg font-bold tracking-tight">Менің толқыным</h1></div>
          <button aria-expanded={settings} aria-label="Толқын баптаулары" onClick={() => { setSettings(!settings); setOptions(false); setConfirm(false); }} className="-mr-2 rounded-full p-2.5 text-white/80 aria-expanded:bg-white/15"><SlidersHorizontal size={18} /></button>
        </div>
        {(station.daily || station.mode !== "mix" || station.genre || station.seeds.length > 0) && (
          <p className="mb-1 text-xs text-white/75">
            {station.daily ? "Күн миксі" : [modes[station.mode], genres[station.genre] ?? bonus[station.genre]
              ?? (station.seeds.length ? "Ұқсас әндер" : "")].filter(Boolean).join(" · ")}
          </p>
        )}
        {top ? <>
          <div className="mt-3 flex items-center gap-3">
            <div className="qm-record" aria-hidden="true">
              <Cover title={top.title} performer={top.performer} className="relative h-8 w-8" rounded="rounded-full" textSize="text-xs" />
            </div>
            <button className="min-w-0 flex-1 text-left" onClick={() => onMore(top)}>
              <span className="block truncate text-[19px] font-bold leading-tight tracking-tight">{top.title}</span>
              <span className="block truncate text-sm text-white/75">{top.performer}</span>
            </button>
            <button className="-mr-2 p-2.5 aria-pressed:text-pink-300" aria-label="Менің музыкама сақтау" aria-pressed={library.has(top.id)} onClick={() => void favorite(top)}>
              <Heart size={21} fill={library.has(top.id) ? "currentColor" : "none"} />
            </button>
          </div>
          <div className="mt-5 flex gap-2">
            <button className="flex flex-1 items-center justify-center gap-2 rounded-full bg-white px-2 py-3 text-sm font-bold text-purple-950 disabled:opacity-60" disabled={busy || loading} onClick={() => play(top)}><Send size={16} /> Чатқа жіберу</button>
            <button className={chip} disabled={loading} onClick={() => feedback("next")}>Келесі <SkipForward size={16} /></button>
          </div>
          <button aria-expanded={options} onClick={() => { setOptions(!options); setSettings(false); }} className="mx-auto -mb-3 mt-1 flex min-h-10 items-center gap-1 text-xs font-medium text-white/75">Ұсынысты бағалау <ChevronDown size={14} className={options ? "rotate-180" : ""} /></button>
          {options && <div className="mt-3 flex flex-wrap gap-2">
            <p className="w-full text-xs text-white/80">{wave?.reasons[0]}</p>
            {([["more", "Ұқсас әндер көбірек"], ["less", "Мұндай әндер азырақ"], ["hide", "Әнді жасыр"], ["block", "Орындаушыны жасыр"]] as const).map(([key, text]) =>
              <button key={key} className={chip} disabled={loading} onClick={() => feedback(key)}>{text}</button>)}
          </div>}
        </> : <div className="text-sm">{loading ? "Толқын дайындалуда…" : "Ән табылмады. Басқа жанрды таңдаңыз."}
          {!loading && <button className={chip} onClick={() => configure(base)}>Аралас толқын</button>}</div>}
        {failed && <button className={chip} onClick={() => void run("open")}>Қайталау</button>}
        {settings && <fieldset disabled={loading} className="mt-4 space-y-3 border-t border-white/20 pt-4">
          <div className="qm-segments" role="group" aria-label="Толқын режимі">
            {(Object.keys(modes) as Station["mode"][]).map(mode =>
              <button key={mode} aria-pressed={station.mode === mode} onClick={() => configure({ mode })}>{modes[mode]}</button>)}
          </div>
          <label className="flex items-center justify-between gap-2 text-[13px] text-white/85">
            Бағыт
            <select className="min-w-0 rounded-xl bg-black/20 px-3 py-2.5 font-semibold text-white scheme-dark"
              value={station.genre} onChange={e => configure({ genre: e.target.value, seeds: e.target.value in bonus ? station.seeds : [] })}>
              <option value="">Барлығы</option>
              <optgroup label="Жанр">{Object.entries(genres).map(([key, label]) =>
                <option key={key} value={key}>{label}</option>)}</optgroup>
              <optgroup label="Тіл мен көңіл күй">{Object.entries(bonus).map(([key, label]) =>
                <option key={key} value={key}>{label}</option>)}</optgroup>
            </select>
          </label>
          {station.mode === "mix" && <>
            <p className="text-[13px] text-white/85">Жаңа әндер үлесі</p>
            <div className="qm-segments" role="group" aria-label="Жаңа әндер үлесі">
              {[20, 40, 60, 80].map(discovery =>
                <button key={discovery} aria-pressed={station.discovery === discovery} onClick={() => configure({ discovery })}>{discovery}%</button>)}
            </div>
          </>}
          <div className="divide-y divide-white/10 text-sm font-medium">
            <button className="block w-full py-3 text-left" onClick={() => void run("daily")}>Күн миксі</button>
            <button className="block w-full py-3 text-left" onClick={() => void run("save")}>Толқынды сақтау</button>
            <button className="block w-full py-3 text-left" onClick={() => void run("stats")}>Статистика</button>
          </div>
          {stats && <div className="rounded-xl bg-black/25 p-3 text-sm">Соңғы 30 күнде чатқа жіберілген әндер
            {!wave?.stats.length && <p>Әзірге дерек жоқ</p>}
            {wave?.stats.map(([name, count]) => <p key={name}>{name} · {count}</p>)}</div>}
          {wave?.saved.map((s, slot) => <button className={chip} key={slot} onClick={() => void run("restore", { slot })}>
            <Radio size={14} /> {slot + 1}. {s.daily ? "Күн миксі" : modes[s.mode]} · {bonus[s.genre] ?? genres[s.genre] ?? s.discovery + "%"}
          </button>)}
          <div><button className="text-xs underline" onClick={() => setConfirm(true)}>Ұсыныстарды қалпына келтіру</button></div>
          {confirm && <div className="rounded-xl bg-black/25 p-3 text-sm">
            Бағалар, жасырылған әндер мен сақталған толқындар өшеді. Плейлистер мен сүйікті әндер қалады.
            <div className="mt-2 flex gap-2"><button className={chip} onClick={() => void run("reset")}>Растау</button><button className={chip} onClick={() => setConfirm(false)}>Болдырмау</button></div>
          </div>}
        </fieldset>}
      </div>
      {wave && wave.tracks.length > 1 && <div className="mt-5">
        <h2 className="mb-3 text-lg font-bold tracking-tight">Сізге ұнауы мүмкін</h2>
        {wave.tracks.slice(1, expanded ? 20 : 4).map((t, i) => <div key={t.id} className="mb-3 flex items-center gap-3">
          <button disabled={busy || loading} className="flex min-w-0 flex-1 items-center gap-3 text-left" onClick={() => play(t)}>
            <Cover title={t.title} performer={t.performer} className="h-11 w-11" />
            <span className="min-w-0 flex-1"><span className="block truncate text-[15px] font-semibold">{t.title}</span>
              <span className="block truncate text-[13px] text-muted">{t.performer}</span>
              {(expanded || wave.tracks.length <= 4) && <span className="block text-xs text-muted">{wave.reasons[i+1]}</span>}
            </span>
          </button>
          <button aria-label="Ән мәзірі" className="-mr-2 p-2.5 text-muted" onClick={() => onMore(t)}><MoreHorizontal size={20} /></button>
        </div>)}
        {wave.tracks.length > 4 && <button aria-expanded={expanded} className="py-1 text-sm font-semibold text-music" onClick={() => { if (!expanded) void run("radio"); setExpanded(!expanded); }}>{expanded ? "Жинау" : "Барлығын көру"}</button>}
      </div>}
    </section>
  );
}
