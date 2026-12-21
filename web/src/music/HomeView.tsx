// Басты: поиск по всему каталогу, новые и популярные, и что ищут, но нет.

import { useEffect, useRef, useState, type ReactNode } from "react";

import { Loader2, Search, SearchX, X } from "../ui-kit/adapters/icons";

import ExternalSongs from "./components/ExternalSongs";

import { musicApi, type Collection, type MusicHome, type Playlist, type Track } from "./api";
import PlaylistCover from "./components/PlaylistCover";
import TrackList from "./components/TrackList";
import { tracksLabel } from "./format";

interface HomeViewProps {
  wave: ReactNode;
  home: MusicHome | null;
  collections: Collection[];
  publicPlaylists: Playlist[];
  failed: boolean;
  busy: boolean;
  onRetry: () => void;
  onImported: () => void;
  onSend: (tracks: Track[]) => void;
  onMore: (track: Track) => void;
  onOpenCollection: (collection: Collection) => void;
  onOpenPlaylist: (playlist: Playlist) => void;
  onRequest: (query: string) => void;
  onAdd: () => void;
}

const DEBOUNCE_MS = 200;
const SHELF_SHOWN = 4;

function useTrackSearch(query: string) {
  const [results, setResults] = useState<Track[] | null | "error">(null);
  useEffect(() => {
    const text = query.trim();
    if (!text) {
      setResults(null);
      return;
    }
    const controller = new AbortController();
    setResults(null);
    const timer = setTimeout(() => {
      musicApi.tracks({ q: text, limit: 50 }, controller.signal).then(
        (found) => !controller.signal.aborted && setResults(found),
        () => !controller.signal.aborted && setResults("error"),
      );
    }, DEBOUNCE_MS);
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [query]);
  return results;
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="mt-6">
      <h2 className="mb-2 flex items-center gap-2 px-4 text-lg font-bold tracking-tight text-text">
        {title}
      </h2>
      <div className="px-2">{children}</div>
    </section>
  );
}

function Rail({ children }: { children: ReactNode }) {
  return <div className="no-scrollbar -mx-2 flex snap-x scroll-px-4 gap-3 overflow-x-auto px-4 pb-1">{children}</div>;
}

function Tile({ seed, collectionKey, title, caption, onClick }: { seed: string; collectionKey?: string; title: string; caption?: string; onClick: () => void }) {
  return (
    <button onClick={onClick} className="w-[39vw] max-w-44 shrink-0 snap-start text-left motion-safe:transition-transform motion-safe:active:scale-[0.98]">
      <div className="aspect-square overflow-hidden rounded-2xl shadow-[0_8px_24px_rgba(0,0,0,0.35)]">
        <PlaylistCover seed={seed} collectionKey={collectionKey} />
      </div>
      <p className="mt-2 truncate text-[14px] font-semibold text-text">{title}</p>
      {caption && <p className="truncate text-xs text-faint">{caption}</p>}
    </button>
  );
}

export default function HomeView(props: HomeViewProps) {
  const { home, collections, publicPlaylists, failed, busy, onRetry, onSend, onMore, onOpenCollection, onOpenPlaylist, onRequest, onAdd } = props;
  const [query, setQuery] = useState("");
  const [showPopular, setShowPopular] = useState(false);
  const [showAllNew, setShowAllNew] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const touch = useRef<{ x: number; y: number } | null>(null);
  const results = useTrackSearch(query);
  const searching = query.trim().length > 0;

  return (
    <div className="pb-6">
      <div className="sticky top-[57px] z-20 bg-bg/90 px-4 pb-2 pt-3 backdrop-blur-xl">
        <form role="search" onSubmit={event => {
          event.preventDefault();
          input.current?.blur();
        }} className="flex items-center gap-2 rounded-2xl border border-white/5 bg-surface px-3.5 py-3 focus-within:border-music/60">
          <button type="submit" aria-label="Іздеу" className="-m-2 p-2 text-faint">
            <Search size={18} />
          </button>
          <input
            ref={input}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Ән немесе орындаушы"
            enterKeyHint="search"
            aria-label="Ән немесе орындаушы"
            className="min-w-0 flex-1 bg-transparent text-base text-text placeholder:text-faint focus:outline-none"
          />
          {query && (
            <button type="button" aria-label="Тазалау" className="text-faint"
              onClick={() => { setQuery(""); input.current?.focus(); }}>
              <X size={18} />
            </button>
          )}
        </form>
      </div>

      <div hidden={searching}>{props.wave}</div>
      {searching ? (
        <div className="px-2 pt-2"
          onTouchStart={event => {
            const first = event.touches[0];
            touch.current = event.touches.length === 1 && input.current === document.activeElement
              ? { x: first.clientX, y: first.clientY } : null;
          }}
          onTouchMove={event => {
            const start = touch.current;
            if (!start || event.touches.length !== 1) return;
            const { clientX, clientY } = event.touches[0];
            const dy = Math.abs(clientY - start.y);
            if (dy >= 8 && dy > Math.abs(clientX - start.x)) {
              touch.current = null;
              input.current?.blur();
            }
          }}
          onWheel={event => { if (event.deltaY) input.current?.blur(); }}
        >
          {results === null ? (
            <div className="flex justify-center py-10 text-muted"><Loader2 className="ui-spinner" /></div>
          ) : results === "error" ? (
            <p role="alert" className="py-10 text-center text-muted">Іздеу сәтсіз аяқталды. Қайта көріңіз.</p>
          ) : results.length || (query.trim().length >= 3 && query.trim().length <= 120) ? (
            <ExternalSongs key={query.trim()} query={query.trim()} busy={busy} local={results}
              onMore={onMore} onSend={onSend} onRequest={onRequest} onImported={props.onImported} />
          ) : (
            <div className="py-10 text-center text-muted">
              <SearchX size={32} className="mx-auto mb-3" />
              Әннің не орындаушының атын нақтылап жазыңыз.
            </div>
          )}
        </div>
      ) : (
        <>

          {failed && !home && (
            <div className="px-4 py-10 text-center">
              <p className="text-[15px] text-muted">Музыка жүктелмеді.</p>
              <button onClick={onRetry} className="mt-3 rounded-full bg-elevated px-5 py-2.5 text-[14px] font-semibold text-text">Қайталау</button>
            </div>
          )}
          {!home && !failed && <div className="flex justify-center py-12 text-muted"><Loader2 className="ui-spinner" /></div>}

          {home && home.recent.length === 0 && (
            <div className="px-6 py-10 text-center">
              <p className="text-[15px] font-semibold text-text">Каталог енді ашылды</p>
              <p className="mt-1 text-[13px] text-muted">Бірінші болып ән қосыңыз — ол бірден бәріне көрінеді.</p>
            </div>
          )}

          {collections.length > 0 && (
            <Section title="Дайын плейлистер">
              <Rail>
                {collections.map((collection) => (
                  <Tile
                    key={collection.key}
                    seed={collection.title}
                    collectionKey={collection.key}
                    title={collection.title}
                    onClick={() => onOpenCollection(collection)}
                  />
                ))}
              </Rail>
            </Section>
          )}

          {publicPlaylists.length > 0 && (
            <Section title="Тыңдаушылардың плейлистері">
              <Rail>
                {publicPlaylists.map((playlist) => (
                  <Tile
                    key={playlist.id}
                    seed={playlist.title}
                    title={playlist.title}
                    caption={`${tracksLabel(playlist.track_count)}${playlist.saves_count ? ` · ${playlist.saves_count} адам сақтады` : ""}`}
                    onClick={() => onOpenPlaylist(playlist)}
                  />
                ))}
              </Rail>
            </Section>
          )}

          {home && home.popular.length > 0 && (
            <Section title="Танымал">
              <TrackList tracks={showPopular ? home.popular : home.popular.slice(0, SHELF_SHOWN)} numbered busy={busy} onSend={onSend} onMore={onMore} />
              {home.popular.length > SHELF_SHOWN && <button className="px-2 py-2 text-sm text-music"
                onClick={() => setShowPopular(!showPopular)}>{showPopular ? "Жинау" : "Тағы көрсету"}</button>}
            </Section>
          )}

          {home && home.recent.length > 0 && (
            <Section title="Жаңа қосылған">
              <TrackList tracks={showAllNew ? home.recent : home.recent.slice(0, SHELF_SHOWN)} busy={busy} onSend={onSend} onMore={onMore} />
              {!showAllNew && home.recent.length > SHELF_SHOWN && (
                <button onClick={() => setShowAllNew(true)} className="mx-2 mt-1 w-[calc(100%-16px)] rounded-2xl bg-surface py-2.5 text-[14px] font-semibold text-muted active:bg-elevated">
                  Тағы көрсету
                </button>
              )}
            </Section>
          )}

          {home && home.requests.length > 0 && (
            <Section title="Іздеп жүр, бірақ әлі жоқ">
              <p className="px-2 pb-2 text-[13px] text-muted">Сізде бар ма? Ботқа жіберіңіз — бәрі рақмет айтады 🙌</p>
              <div className="flex flex-wrap gap-2 px-2">
                {home.requests.map((request) => (
                  <button key={request.query} onClick={onAdd} className="rounded-full border border-white/10 bg-surface px-3 py-1.5 text-[13px] text-text active:bg-elevated">
                    {request.query}
                    {request.votes > 1 && <span className="ml-1.5 text-music">×{request.votes}</span>}
                  </button>
                ))}
              </div>
            </Section>
          )}
        </>
      )}
    </div>
  );
}
