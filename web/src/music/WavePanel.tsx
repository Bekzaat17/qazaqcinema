import { useEffect, useRef, useState } from "react";
import { AudioLines, ChevronDown, Heart, LockKeyhole, Radio, Send, SkipForward, SlidersHorizontal } from "../ui-kit/adapters/icons";
import { ApiError } from "../lib/api";
import { type Wave, type WaveAction, type Station, type Track, musicApi, waveRequest } from "./api";
import { useLibrary } from "./useLibrary";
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

interface Props {
  seed: number[];
  onStarted: () => void;
  busy: boolean;
  onSend: (tracks: Track[]) => void;
  onMore: (track: Track) => void;
  onSubscribe: () => void;
  onToast: (text: string) => void;
}

export default function WavePanel({ seed, onStarted, busy, onSend, onMore, onSubscribe, onToast }: Props) {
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
  const expires = Date.parse(wave?.expires_at ?? "");
  const premium = expires > Date.now();
  const lock = premium ? null : <LockKeyhole size={12} />;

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
      if (action === "configure" || action === "restore" || action === "daily") setSettings(false);
    } catch (error) {
      if (error instanceof ApiError && error.status === 403) onSubscribe();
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

  useEffect(() => {
    if (!Number.isFinite(expires)) return;
    let timer: number;
    function check() {
      window.clearTimeout(timer);
      if (expires <= Date.now()) {
        setWave(null);
        setStats(false);
        void run("open");
      } else {
        timer = window.setTimeout(check, Math.min(expires - Date.now() + 50, 86400000));
      }
    }
    check();
    document.addEventListener("visibilitychange", check);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", check);
    };
  }, [expires]);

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
      <div className="relative isolate overflow-hidden rounded-[26px] border border-white/10 bg-[linear-gradient(125deg,#391676,#832c9e_62%,#c94789)] p-4 text-white">
        <svg className="pointer-events-none absolute -right-3 top-0 -z-10 h-36 w-2/3 opacity-35" viewBox="0 0 240 150" preserveAspectRatio="none" aria-hidden="true">
          {Array.from({ length: 17 }, (_, i) => <path key={i} d={`M-10 ${23+i*7} C80 ${-42+i*10} 95 ${183-i*10} 250 ${23+i*4}`} fill="none" stroke="#ffc7fd" strokeWidth="1.5" />)}
        </svg>
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2"><AudioLines size={23} /><h1 className="text-xl font-extrabold tracking-tight">Менің толқыным</h1></div>
          <button aria-expanded={settings} aria-label="Толқын баптаулары" onClick={() => { setSettings(!settings); setConfirm(false); }} className="rounded-full bg-black/25 p-2.5"><SlidersHorizontal size={18} /></button>
        </div>
        <p className="mb-4 text-xs text-white/85">{station.daily ? "Күн миксі" : modes[station.mode]} · {genres[station.genre] ?? bonus[station.genre] ?? (station.seeds.length ? "Ұқсас әндер" : "Сіздің талғамыңызға сай")}</p>
        {top ? <>
          <div className="flex items-center gap-3 rounded-2xl bg-black/25 p-2.5">
            <Cover title={top.title} performer={top.performer} className="h-14 w-14" textSize="text-lg" />
            <button className="min-w-0 flex-1 text-left" onClick={() => onMore(top)}>
              <span className="block truncate font-bold">{top.title}</span>
              <span className="block truncate text-sm text-white/75">{top.performer}</span>
            </button>
            <button className="p-2" aria-label="Менің музыкама сақтау" aria-pressed={library.has(top.id)} onClick={() => void favorite(top)}>
              <Heart size={21} fill={library.has(top.id) ? "currentColor" : "none"} />
            </button>
          </div>
          <p className="mt-2 truncate text-xs text-white/85">{wave?.reasons[0]}</p>
          <div className="mt-4 flex gap-2">
            <button className="flex flex-1 items-center justify-center gap-2 rounded-full bg-white px-2 py-3 text-sm font-bold text-purple-950 disabled:opacity-60" disabled={busy || loading} onClick={() => play(top)}><Send size={16} /> Чатқа жіберу</button>
            <button className={chip} disabled={loading} onClick={() => feedback("next")}>Келесі <SkipForward size={16} /></button>
          </div>
          <button aria-expanded={options} onClick={() => setOptions(!options)} className="mt-3 flex items-center gap-1 text-xs font-semibold">Ұсынысты бағалау <ChevronDown size={15} /></button>
          {options && <div className="mt-2 flex flex-wrap gap-2">
            {([["more", "Ұқсас әндер көбірек"], ["less", "Мұндай әндер азырақ"], ["hide", "Әнді жасыр"], ["block", "Орындаушыны жасыр"]] as const).map(([key, text]) =>
              <button key={key} className={chip} disabled={loading} onClick={() => feedback(key)}>{text}</button>)}
          </div>}
        </> : <div className="text-sm">{loading ? "Толқын дайындалуда…" : "Ән табылмады. Басқа жанрды таңдаңыз."}
          {!loading && <button className={chip} onClick={() => configure(base)}>Аралас толқын</button>}</div>}
        {failed && <button className={chip} onClick={() => void run("open")}>Қайталау</button>}
        {settings && <fieldset disabled={loading} className="mt-4 space-y-3 border-t border-white/20 pt-4">
          <div className="flex flex-wrap gap-2">{(Object.keys(modes) as Station["mode"][]).map(mode =>
            <button key={mode} aria-pressed={station.mode === mode} className={chip} onClick={() => configure({ mode })}>{modes[mode]}</button>)}</div>
          <div className="flex flex-wrap gap-2">{Object.entries({ "": "Барлығы", ...genres }).map(([genre, label]) =>
            <button className={chip} key={genre} aria-pressed={genre === station.genre} onClick={() => configure({ genre, seeds: [] })}>{label}</button>)}</div>
          <p className="text-xs font-bold text-white/90">QazaqCinema жазылымымен</p>
          <div className="flex flex-wrap gap-2">{Object.entries(bonus).map(([genre, label]) =>
            <button key={genre} className={chip} aria-pressed={genre === station.genre} onClick={() => configure({ genre })}>{lock}{label}</button>)}</div>
          <div className="flex flex-wrap gap-2">
            <button className={chip} onClick={() => void run("daily")}>{lock}Күн миксі</button>
            <button className={chip} onClick={() => void run("save")}>{lock}Толқынды сақтау</button>
            <button className={chip} onClick={() => void run("stats")}>{lock}Статистика</button>
          </div>
          <p className="text-xs">Аралас толқындағы жаңа әндер үлесі</p>
          <div className="flex flex-wrap gap-2">{[20, 40, 60, 80].map(discovery =>
            <button className={chip} key={discovery} aria-pressed={station.discovery === discovery && station.mode === "mix"} onClick={() => configure({ discovery, mode: "mix" })}>{discovery !== 40 && lock}{discovery}%</button>)}</div>
          {premium && stats && <div className="rounded-xl bg-black/25 p-3 text-sm">Соңғы 30 күнде чатқа жіберілген әндер
            {!wave?.stats.length && <p>Әзірге дерек жоқ</p>}
            {wave?.stats.map(([name, count]) => <p key={name}>{name} · {count}</p>)}</div>}
          {premium && wave?.saved.map((s, slot) => <button className={chip} key={slot} onClick={() => void run("restore", { slot })}>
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
        <h2 className="mb-3 text-[17px] font-bold tracking-tight">Сізге ұнауы мүмкін</h2>
        {wave.tracks.slice(1, expanded ? 20 : 4).map((t, i) => <div key={t.id} className="mb-3 flex items-center gap-3">
          <button disabled={busy || loading} className="flex min-w-0 flex-1 items-center gap-3 text-left" onClick={() => play(t)}>
            <Cover title={t.title} performer={t.performer} className="h-11 w-11" />
            <span className="min-w-0"><span className="block truncate text-sm font-semibold">{t.title} · {t.performer}</span>
              <span className="block truncate text-xs text-muted">{wave.reasons[i+1]}</span></span>
          </button>
          <button aria-label="Ән мәзірі" className="p-2" onClick={() => onMore(t)}>•••</button>
        </div>)}
        {wave.tracks.length > 4 && <button className="text-sm font-semibold text-music" onClick={() => { if (!expanded) void run("radio"); setExpanded(!expanded); }}>{expanded ? "Жинау" : "Барлығын көру"}</button>}
      </div>}
    </section>
  );
}
