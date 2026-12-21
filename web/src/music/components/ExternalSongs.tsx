import { useEffect, useState } from "react";
import { ApiError } from "../../lib/api";
import { Download, Heart, Loader2, SearchX } from "../../ui-kit/adapters/icons";
import { musicApi, type SongHit, type Track } from "../api";
import { duration } from "../format";
import { FIRST_PAGE, mergeHits, PAGE_STEP, retryPlan, searchPage } from "../searchPages";
import { useLibrary } from "../useLibrary";
import Cover from "./Cover";
import TrackList from "./TrackList";
import TrackRow from "./TrackRow";

interface Props {
  query: string;
  local: Track[];
  busy: boolean;
  onMore: (track: Track) => void;
  onSend: (tracks: Track[]) => void;
  onRequest: (query: string) => void;
  onImported: () => void;
}

export default function ExternalSongs({ query, local, busy, onMore, onSend, onRequest, onImported }: Props) {
  const [limit, setLimit] = useState(FIRST_PAGE);
  const [hits, setHits] = useState<SongHit[]>([]);

  const { matches, suggestions, external, needed, more } = searchPage(query, local, limit);
  const [loading, setLoading] = useState(needed > 0);
  const [saved, setSaved] = useState<Record<string, Track>>({});
  const [pending, setPending] = useState("");
  const [error, setError] = useState("");
  const [resumeTime, setResumeTime] = useState("");
  const [pause, setPause] = useState<"waiting" | "retry" | null>(null);
  const [retry, setRetry] = useState(0);
  const library = useLibrary();

  useEffect(() => {
    if (!needed) return;
    const abort = new AbortController();
    setPause(null);
    setLoading(true);
    setError("");
    let timer: ReturnType<typeof setTimeout>;
    function load(repeated: boolean) {
      setPause(null);
      setLoading(true);
      musicApi.external(query, abort.signal, needed, limit > FIRST_PAGE).then(
        (result) => {
          const { items, retry_after } = Array.isArray(result)
            ? { items: result, retry_after: 0 } : result;
          if (abort.signal.aborted) return;
          setHits(prev => mergeHits(prev, items, needed));
          const plan = retryPlan(retry_after, repeated);
          if (plan) {
            setResumeTime(retry_after >= 60
              ? new Date(Date.now() + plan.delayMs).toLocaleTimeString("kk-KZ", {
                hour: "2-digit", minute: "2-digit", second: "2-digit",
              })
              : "");
            setPause("waiting");
            timer = setTimeout(() => {
              if (abort.signal.aborted) return;
              if (plan.automatic && !document.hidden) load(true);
              else setPause("retry");
            }, plan.delayMs);
          }
          setLoading(false);
        },
        (e) => {
          if (abort.signal.aborted) return;
          setError(e instanceof ApiError && e.status === 429
            ? "Іздеу лимитіне жеттіңіз. Бір минуттан кейін қайталаңыз."
            : "Іздеу уақытша қолжетімсіз.");
          setLoading(false);
        },
      );
    }
    timer = setTimeout(() => load(false), limit === FIRST_PAGE ? 120 : 0);
    return () => { clearTimeout(timer); abort.abort(); };
  }, [query, retry, needed, limit]);

  async function add(hit: SongHit, send: boolean) {
    if (busy || pending) return;
    setPending(hit.id);
    setError("");
    try {
      const track = await musicApi.importSong(hit.id);
      library.markSaved(track.id);
      onImported();
      setSaved((prev) => ({ ...prev, [hit.id]: track }));
      if (send) onSend([track]);
    } catch (e) {
      setError(e instanceof ApiError && e.status === 429
        ? "Лимитке жеттіңіз. Кейінірек қайталаңыз."
        : "Әнді қосу мүмкін болмады. Іздеуді қайталаңыз.");
    } finally {
      setPending("");
    }
  }

  return <div className="pb-6">
    <TrackList tracks={matches.slice(0, limit)} busy={busy} onSend={onSend} onMore={onMore} />
    {hits[0]?.suggestion && (
      <h2 className="px-2 py-2 text-sm font-semibold text-muted">Ұқсас әндер</h2>
    )}
    {hits.map((hit) => {
      const track = saved[hit.id];
      if (track) return <TrackRow key={hit.id} track={track} busy={busy}
        onPlay={() => onSend([track])} onMore={() => onMore(track)} />;
      return <div key={hit.id} className="flex items-center gap-2 rounded-2xl px-2 py-1.5">
        <button className="flex min-w-0 flex-1 items-center gap-3 text-left"
          disabled={busy || !!pending} onClick={() => void add(hit, true)}
          aria-label={hit.title + " — Telegram-да тыңдау"}>
          <Cover title={hit.title} performer={hit.performer} />
          <div className="min-w-0 flex-1">
            <p className="truncate text-[15px] font-semibold text-text">{hit.title}</p>
            <p className="truncate text-[13px] text-muted">{hit.performer}</p>
            <p className="text-xs text-faint">{duration(hit.duration_sec)} · {(hit.size / 1e6).toFixed(1)} МБ</p>
          </div>
        </button>
        <button className="rounded-full p-2.5 text-music" disabled={busy || !!pending}
          aria-label="Менің музыкама қосу" onClick={() => void add(hit, false)}>
          {pending === hit.id ? <Loader2 className="ui-spinner" size={20} /> : <Heart size={20} />}
        </button>
        <button className="rounded-full p-2.5 text-text" disabled={busy || !!pending}
          aria-label="Telegram арқылы жүктеп алу" onClick={() => void add(hit, true)}>
          <Download size={20} />
        </button>
      </div>;
    })}
    {!loading && !hits.length && suggestions.length > 0 && <>
      <h2 className="px-2 py-2 text-sm font-semibold text-muted">Ұқсас әндер</h2>
      <TrackList tracks={suggestions} busy={busy} onSend={onSend} onMore={onMore} />
    </>}
    {hits.length > 0 && <p className="px-3 py-2 text-xs text-muted">
      Жүктеу үшін әнді Telegram чатыңызға жібереміз.
    </p>}
    {loading && <div role="status" className="flex justify-center gap-2 py-5 text-muted">
      <Loader2 className="ui-spinner" /> Ән іздеп жатырмыз…
    </div>}
    {pause === "waiting" && <p role="status" className="p-3 text-center text-sm text-muted">
      {resumeTime
        ? `Қосымша іздеу ${resumeTime} уақытынан кейін қолжетімді болады.`
        : "Іздеуге уақытша шектеу қойылды. Сәл күте тұрыңыз."}
    </p>}
    {!loading && pause !== "waiting" && !error && (more || pause) && <button disabled={!!pending || busy}
      onClick={() => pause ? setRetry(n => n + 1) : setLimit(n => n + PAGE_STEP)}
      className="mt-3 w-full rounded-2xl bg-elevated px-4 py-3 text-sm font-semibold text-music">
      {pause ? "Қайталау" : hits.length || local.length ? "Тағы көрсету" : "Тағы іздеу"}
    </button>}
    {error ? <div role="alert" className="p-4 text-center text-sm text-muted">
      {error} <button className="font-semibold text-music" disabled={!!pending}
        onClick={() => setRetry((n) => n + 1)}>Қайталау</button>
    </div> : !loading && !pause && !hits.length && !local.length && <div className="p-5 text-center text-muted">
      <SearchX className="mx-auto mb-3" /> «{query}» әзірге жоқ
    </div>}
    {external && !loading && <button onClick={() => onRequest(query)} className="mt-3 w-full rounded-2xl bg-elevated px-4 py-3 text-sm font-semibold text-text">
      Таппадым — сұраныс қалдыру
    </button>}
  </div>;
}
