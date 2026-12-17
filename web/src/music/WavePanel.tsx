import { useEffect, useRef, useState } from "react";
import { ArrowLeft, Heart, MoreHorizontal, Radio, Send, SkipForward } from "../ui-kit/adapters/icons";
import { ApiError } from "../lib/api";
import { type Wave, type WaveAction, type Station, type Track, musicApi, waveRequest } from "./api";
import { useLibrary } from "./useLibrary";
import Sheet from "../ui/Sheet";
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
  menu: boolean;
  onMenu: (value: boolean) => void;
  onBack: () => void;
  seed: number[];
  onStarted: () => void;
  busy: boolean;
  onSend: (tracks: Track[]) => void;
  onMore: (track: Track) => void;
  onDenied: () => void;
  onToast: (text: string) => void;
}

export default function WavePanel({ menu, onMenu, onBack, seed, onStarted, busy, onSend, onMore, onDenied, onToast }: Props) {
  const [wave, setWave] = useState<Wave | null>(null);
  const [loading, setLoading] = useState(false);
  const [settings, setSettings] = useState(false);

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
      if (action !== "stats" && action !== "save" && action !== "configure") onMenu(false);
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
    else void run("radio");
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

  function closeMenu() {
    setSettings(false);
    setStats(false);
    setConfirm(false);
    onMenu(false);
  }

  return (
    <section className="qm-player px-5 text-center">
      <div className="flex items-center justify-between py-2">
        <button aria-label="Артқа" onClick={onBack} className="-ml-2 p-2.5"><ArrowLeft size={22} /></button>
        <h1 className="text-lg font-bold tracking-tight">Менің толқыным</h1>
        <button aria-label="Толқын мәзірі" onClick={() => { setSettings(false); setStats(false); setConfirm(false); onMenu(true); }}
          className="-mr-2 p-2.5"><MoreHorizontal size={23} /></button>
      </div>
      {top ? <>
        <button aria-label="Ән мәзірі" onClick={() => onMore(top)} className="qm-art">
          <Cover title={top.title} performer={top.performer} className="h-full w-full" rounded="rounded-[22px]" />
        </button>
        <div className="mx-auto mt-5 max-w-md">
          <h2 className="line-clamp-2 break-words text-2xl font-bold leading-tight tracking-tight">{top.title}</h2>
          <p className="mt-1 truncate text-base text-muted">{top.performer}</p>
        </div>
        <div className="mx-auto mt-6 flex max-w-sm items-center justify-between gap-2">
          <button className="p-2.5 aria-pressed:text-pink-300" aria-label="Менің музыкама сақтау"
            aria-pressed={library.has(top.id)} onClick={() => void favorite(top)}>
            <Heart size={25} fill={library.has(top.id) ? "currentColor" : "none"} />
          </button>
          <button className="inline-flex min-h-12 flex-1 items-center justify-center gap-2 rounded-full bg-white px-2 text-sm font-bold text-black disabled:opacity-60"
            disabled={busy || loading} onClick={() => play(top)}><Send size={17} /> Чатқа жіберу</button>
          <button className="p-2.5" aria-label="Келесі ән" disabled={loading} onClick={() => feedback("next")}>
            <SkipForward size={25} />
          </button>
        </div>
      </> : <div className="py-20 text-sm text-muted" role="status">
        {loading ? "Толқын дайындалуда…" : failed ? "Толқынды жүктеу мүмкін болмады" : "Осы таңдауда басқа ән жоқ"}
        {!loading && !failed && <div className="mt-4"><button className={chip} onClick={() => configure(base)}>Аралас толқын</button></div>}
      </div>}
      {failed && <button className={chip} onClick={() => void run("open")}>Қайталау</button>}
      <Sheet open={menu} onClose={closeMenu} labelledBy="wave-title">
        <div className="px-5 pb-4 text-left">
          <h2 id="wave-title" className="text-lg font-semibold">Менің толқыным</h2>
          {!settings && wave && wave.tracks.length > 1 && (
            <details className="mt-2">
              <summary className="cursor-pointer py-2 text-sm text-music">Келесі әндер</summary>
              {wave.tracks.slice(1).map((t, i) => (
                <button key={t.id} disabled={busy || loading} className="flex w-full items-center gap-3 py-2 text-left"
                  onClick={() => { closeMenu(); play(t); }}>
                  <Cover title={t.title} performer={t.performer} className="h-10 w-10" />
                  <span className="min-w-0">
                    <span className="block truncate text-sm font-semibold">{t.title} · {t.performer}</span>
                    <span className="block text-xs text-muted">{wave.reasons[i + 1]}</span>
                  </span>
                </button>
              ))}
            </details>
          )}
          {top && !settings && <>
            <p className="mt-1 text-sm text-muted">{wave?.reasons[0]}</p>
            <div className="mt-3 divide-y divide-white/10 text-sm">
              {([["more", "Ұқсас әндер көбірек"], ["less", "Мұндай әндер азырақ"], ["hide", "Әнді жасыр"], ["block", "Орындаушыны жасыр"]] as const).map(([key, text]) =>
                <button key={key} className="block w-full py-3 text-left" disabled={loading} onClick={() => feedback(key)}>{text}</button>)}
            </div>
          </>}
          <button aria-expanded={settings} onClick={() => setSettings(!settings)} className="w-full py-3 text-left text-sm font-semibold text-music">
            {settings ? "Артқа" : "Толқын баптаулары"}
          </button>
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
      </Sheet>
    </section>
  );
}
