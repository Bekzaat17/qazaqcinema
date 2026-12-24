// Оркестратор Mini App: главный экран, стек оверлеев (карточка → пэйволл, профиль,
// хэндофф-модалка) и правила продукта — кому что показать на «Көру». Один экран,
// навигация — состоянием. Как добываются данные, ищутся фильмы и просится право писать —
// в хуках `useAppData`, `useSearch`, `useWriteAccessPrompt`.

import { useCallback, useEffect, useRef, useState } from "react";

import BotStartSheet from "./components/BotStartSheet";
import CatalogView from "./components/CatalogView";
import ChannelGateSheet from "./components/ChannelGateSheet";
import FavoritesView from "./components/FavoritesView";
import Hero from "./components/Hero";
import HandoffModal from "./components/HandoffModal";
import HomeSkeleton from "./components/HomeSkeleton";
import MovieSheet from "./components/MovieSheet";
import Paywall from "./components/Paywall";
import PosterCard from "./components/PosterCard";
import InviteCard from "./components/InviteCard";
import PromoBanner from "./components/PromoBanner";
import ProfileSheet from "./components/ProfileSheet";
import SearchBar from "./components/SearchBar";
import Shelf from "./components/Shelf";
import SupportSheet from "./components/SupportSheet";
import TabBar, { type Tab } from "./components/TabBar";
import WeeklyPickSheet from "./components/WeeklyPickSheet";
import {
  CatalogEmpty,
  LoadError,
  NotInTelegram,
  SearchEmpty,
  SearchFailed,
  SessionExpired,
} from "./components/States";
import StatusBanner from "./components/StatusBanner";
import TopBar from "./components/TopBar";
import Toast from "./components/Toast";
import { useAppData } from "./hooks/useAppData";
import { useAppVersion } from "./hooks/useAppVersion";
import { FavoritesProvider } from "./hooks/useFavorites";
import { WeeklyPickProvider } from "./hooks/useWeeklyPick";
import { useOnResume } from "./hooks/useOnResume";
import { useSearch } from "./hooks/useSearch";
import { useTelegramBackButton } from "./hooks/useTelegramBackButton";
import { useWriteAccessPrompt } from "./hooks/useWriteAccessPrompt";
import { ApiError, NetworkError, api, type Auth, type Movie, type UserStatus } from "./lib/api";
import { saveLastPage } from "./lib/lastPage";
import { clearPaymentReturn, savePaymentReturn } from "./lib/paymentReturn";
import { promoTariff } from "./lib/format";
import { getStartOffer, getTelegramUser, haptic } from "./lib/telegram";
import Skeleton from "./ui/Skeleton";

/**
 * Текст ошибки для тоста. Каждый случай — свой совет, потому что действия разные:
 * проверить связь / подождать / попробовать снова.
 *
 * До этого всё сводилось к одному «қате шықты, қайталап көріңіз», и на 429 человек по
 * этому совету жал снова, только усугубляя лимит.
 */
function failureText(e: unknown): string {
  if (e instanceof NetworkError) return "Байланыс жоқ. Қайталап көріңіз.";
  if (!(e instanceof ApiError)) return "Қате шықты, қайталап көріңіз";
  // 429 — наш лимитер (ключ по IP, а мобильные сидят за общим CGNAT).
  // 503 — Telegram не принял отправку сейчас (флуд-лимит на всплеске, сеть, 5xx).
  // Оба лечатся паузой, а не повтором вплотную, — так и говорим.
  if (e.status === 429 || e.status === 503) return "Сәл күте тұрып, қайталаңыз.";
  return "Қате шықты, қайталап көріңіз";
}

export default function App() {
  const [tab, setTab] = useState<Tab>("home");
  const [selected, setSelected] = useState<Movie | null>(null);
  const [paywallOpen, setPaywallOpen] = useState(false);
  const [paywallMovie, setPaywallMovie] = useState<Movie | null>(null);
  const [profileOpen, setProfileOpen] = useState(false);
  const [supportOpen, setSupportOpen] = useState(false);
  const [handoffOpen, setHandoffOpen] = useState(false);
  const [handoffGift, setHandoffGift] = useState(false);
  const [handoffDaily, setHandoffDaily] = useState(false);
  const [pickOpen, setPickOpen] = useState(false);
  const [gateOpen, setGateOpen] = useState(false);
  const [botStartOpen, setBotStartOpen] = useState(false);
  const [pickMovie, setPickMovie] = useState<Movie | null>(null);
  const [watching, setWatching] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  const openProfile = useCallback(() => setProfileOpen(true), []);

  // Сеттеры состояния (стабильные) — то, чем хук данных открывает карточку по deep-link,
  // возвращает прошлую вкладку и сообщает о решении по чеку.
  const {
    phase,
    auth,
    setAuth,
    status,
    shelves,
    tariffs,
    hero,
    heroFreeUntil,
    reload,
    refreshAuth,
    refreshContent,
  } = useAppData({
    onOpenMovie: setSelected,
    onOpenProfile: openProfile,
    onRestoreTab: setTab,
    onToast: setToast,
  });
  const search = useSearch();

  // Объявлены здесь, а не рядом с местом использования: на них завязан эффект «возврат в
  // приложение» ниже, а обращение к const из его списка зависимостей до объявления —
  // ошибка времени выполнения (временная мёртвая зона), а не просто нестройность.
  const updateReady = useAppVersion();
  const anyOverlay =
    handoffOpen ||
    paywallOpen ||
    pickOpen ||
    gateOpen ||
    botStartOpen ||
    supportOpen ||
    !!selected ||
    profileOpen;

  const hasAccess = auth?.has_access ?? false;
  // Недельный бесплатный выбор. Пока авторизация не доехала, считаем его недоступным:
  // ложное приглашение с последующим 403 хуже, чем пэйволл, который сервер подтвердит.
  //
  // ⚠️ У подписчика вся эта механика ПУСТАЯ — и это единственное место, где так решено.
  // Ему недельный выбор не нужен (у него доступ ко всему), а каждая кнопка и строка про
  // него — лишний шум на экране человека, который уже заплатил.
  const weeklyPickAvailable = !hasAccess && (auth?.weekly_pick_available ?? false);
  const weeklyMovieId = hasAccess ? null : (auth?.weekly_movie_id ?? null);
  const weekEndsAt = hasAccess ? null : (auth?.week_ends_at ?? null);
  // Фильм, подаренный прошлой одноразовой механикой: у новых всегда null.
  const legacyGiftedMovieId = auth?.free_view_movie_id ?? null;
  const channelUsername = auth?.channel_username ?? "";
  // Фильм дня: бесплатен сегодня всем и подарка НЕ тратит. Признак берём из hero — тот
  // же источник, что и у выдачи (бэк сверяет id сам), поэтому «Тегін көру» не может
  // привести к 403.
  const dailyMovieId = heroFreeUntil !== null ? (hero?.id ?? null) : null;
  // Чат с ботом. Пока авторизация не доехала — считаем, что он есть: ложная шторка
  // «откройте бота» тем, у кого всё в порядке, хуже, чем один честный 409 от сервера.
  const botStarted = auth?.bot_started ?? true;

  // Возврат из чата с ботом (там же приходит DM об активации) — самый частый момент,
  // когда статус уже поменялся, а экран об этом ещё не знает.
  const onResume = useCallback(() => {
    // Подтверждение «видео отправлено» живёт ровно до ухода в чат. Свёрнутая Mini App
    // не умирает, и без этой строки человек, вернувшийся из чата (где он видео и
    // посмотрел), снова упирается в модалку о том, что давно случилось, — приложение
    // выглядит застрявшим на шаге, который он прошёл.
    setHandoffOpen(false);
    // Вышла новая версия приложения — применяем её ИМЕННО ЗДЕСЬ. Человек только что
    // вернулся в приложение, ничего не заполняет, и перезагрузка для него неотличима
    // от обычного открытия. Но не поверх открытой шторки: посреди оплаты или загрузки
    // чека reload стёр бы наполовину пройденный шаг.
    if (updateReady && !anyOverlay) {
      window.location.reload();
      return;
    }
    void refreshAuth();
    void refreshContent();
  }, [updateReady, anyOverlay, refreshAuth, refreshContent]);
  useOnResume(phase === "ready", onResume);

  // Человек сходил в бота и вернулся — шторка «Ботты ашу» больше не нужна и должна уйти
  // сама. Держать её открытой поверх готового к работе приложения значит требовать ещё
  // одно действие ровно после того, как человек сделал то, о чём просили.
  useEffect(() => {
    if (botStarted) setBotStartOpen(false);
  }, [botStarted]);

  // Право писать в личку просим сами, на входе: без него фильм человеку не отправить.
  useWriteAccessPrompt(phase === "ready" && !botStarted, setAuth);

  // Запоминаем экран (вкладка + открытая карточка) — чтобы вернуть его при заходе в
  // ближайший час. Пишем на каждое изменение: заход можно и не «закрыть» по-человечески.
  useEffect(() => {
    if (phase !== "ready") return;
    saveLastPage({ tab, movieId: selected?.id ?? null });
  }, [phase, tab, selected]);

  // Единая нативная кнопка «назад»: закрывает оверлеи (сверху вниз), а на вкладке
  // «Каталог» без оверлеев — возвращает на «Басты» (таб — не оверлей, но выход логичен).
  const onBack = useCallback(() => {
    if (handoffOpen) setHandoffOpen(false);
    else if (paywallOpen) setPaywallOpen(false);
    else if (pickOpen) setPickOpen(false);
    else if (gateOpen) setGateOpen(false);
    else if (supportOpen) setSupportOpen(false);
    else if (selected) setSelected(null);
    else if (botStartOpen) setBotStartOpen(false);
    else if (profileOpen) setProfileOpen(false);
    else if (tab !== "home") setTab("home");
  }, [handoffOpen, paywallOpen, pickOpen, gateOpen, botStartOpen, supportOpen, selected, profileOpen, tab]);
  useTelegramBackButton(anyOverlay || tab !== "home", onBack);

  /**
   * Показать пэйволл. `track` — писать ли событие воронки (по умолчанию да).
   *
   * Логируем ИМЕННО здесь: это единственное место, через которое проходят все дороги к
   * пэйволлу, и единственный способ для сервера вообще узнать о нём — решение «доступа
   * нет» фронт принимает сам, ничего не спрашивая. `track: false` передаётся там, где
   * сервер уже записал событие своей стороной (ответ 403 на «Көру»), иначе один упор
   * считался бы дважды.
   */
  const openPaywall = useCallback((movie: Movie | null, track = true) => {
    if (hasAccess) return;
    setPaywallMovie(movie);
    setPaywallOpen(true);
    // Фоном и без ожидания: метрика не имеет права задерживать шторку или ронять её
    // показ, если запрос не прошёл.
    if (track) void api.trackPaywall(movie?.id ?? null).catch(() => {});
  }, [hasAccess]);

  // Акция, которая этому человеку сейчас продаётся (бэк отдаёт её в срок и один раз).
  const promo = promoTariff(tariffs);
  const showPromo = Boolean(promo) && !hasAccess && status !== "pending_review";

  // Кнопка рассылки об акции ведёт в приложение с `?offer=1`: сразу открываем пэйволл,
  // иначе человек пришёл за ценой и должен ещё искать, где её взять. Один раз за заход.
  const offerHandled = useRef(false);
  useEffect(() => {
    if (phase !== "ready" || offerHandled.current) return;
    offerHandled.current = true;
    // Не только при акции: напоминание о конце суток ведёт сюда же, и обычный месяц
    // человеку тоже нужно показать сразу.
    if (getStartOffer()) openPaywall(null);
  }, [phase, openPaywall]);

  /** Отправка видео. `useWeeklyPick` — согласие потратить неделю (только из шторки). */
  const requestPlay = useCallback(
    async (movie: Movie, useWeeklyPick: boolean) => {
      setWatching(true);
      try {
        const res = await api.play(movie.id, useWeeklyPick);
        haptic.success();
        setSelected(null);
        setPickOpen(false);
        setGateOpen(false);
        // «Апталық таңдауыңыз жіберілді» — только про недельный выбор. Старый одноразовый
        // подарок сюда не попадает: для него это просто «видео жіберілді», и назвать его
        // недельным выбором значило бы соврать человеку про срок.
        setHandoffGift(res.gift && movie.id !== legacyGiftedMovieId);
        setHandoffDaily(res.daily);
        setHandoffOpen(true);
        // Выбор потрачен — состояние живёт на сервере, поэтому забираем его свежим: от
        // него зависит и бейдж на постере, и что покажут остальные фильмы.
        if (res.gift) void refreshAuth();
      } catch (e) {
        if (e instanceof ApiError && e.code === "need_channel") {
          // Не стена, а один шаг до цели: зовём в канал, а не в кассу. Событие гейта
          // сервер записал сам — здесь не дублируем.
          haptic.warning();
          setPickOpen(false);
          setSelected(null);
          setPickMovie(movie);
          setGateOpen(true);
        } else if (e instanceof ApiError && e.status === 403) {
          setPickOpen(false);
          setGateOpen(false);
          // Доступ устарел — сервер источник правды. Событие пэйволла он записал сам
          // (`PlaybackService` пишет его на отказе), поэтому здесь не дублируем.
          openPaywall(movie, false);
        } else if (e instanceof ApiError && e.status === 404) {
          setToast("Фильм табылмады");
        } else if (e instanceof ApiError && e.status === 409) {
          // Сервер не достучался до лички: чат закрыт или бот заблокирован. Он уже снял
          // признак у себя — снимаем и локально, чтобы следующее «Көру» вело в бота сразу.
          setPickOpen(false);
          setGateOpen(false);
          setAuth((prev) => (prev ? { ...prev, bot_started: false } : prev));
          setBotStartOpen(true);
        } else {
          // Сеть, таймаут, 429, 5xx (например, флуд-лимит Telegram на всплеске из канала).
          // Совет юзеру в каждом случае разный, и общее «қате шықты» на 429 толкало его
          // жать снова, только усугубляя лимит.
          setToast(failureText(e));
        }
      } finally {
        setWatching(false);
      }
    },
    [legacyGiftedMovieId, openPaywall, refreshAuth],
  );

  const handleWatch = useCallback(
    async (movie: Movie) => {
      // Порядок ветвей = порядок воронки: подписка → фильм дня → свой недельный фильм →
      // старый подарок → приглашение к недельному выбору → пэйволл. Платить просим
      // ПОСЛЕДНИМ и только когда предложить больше нечего — в этом весь смысл «сначала
      // ценность, потом оплата». Фильм дня идёт до выбора: он бесплатен сам по себе, и
      // тратить на него неделю (или показывать шторку «потратить таңдау?») было бы обманом.
      //
      // Про чат с ботом здесь НЕ спрашиваем: в этих трёх случаях попытка ничего не стоит,
      // а признак у нас может быть устаревшим (человек начал чат до появления колонки).
      // Не дошло — сервер ответит 409, и шторку покажет обработчик ошибки; дошло — флаг
      // на бэке починится сам. Так мы не гоним в бота тех, у кого и так всё работает.
      if (
        hasAccess ||
        movie.id === dailyMovieId ||
        movie.id === weeklyMovieId ||
        movie.id === legacyGiftedMovieId
      ) {
        await requestPlay(movie, false);
        return;
      }
      // Авторизация не доехала (сеть моргнула на входе) — мы НЕ ЗНАЕМ, есть ли подарок и
      // доступ. Единственное, чего тут нельзя делать, — показывать пэйволл: человек,
      // пришедший из канала за бесплатным фильмом дня, получил бы просьбу заплатить за
      // то, что ему положено даром, хотя сервер отдал бы это без вопросов
      // (`PlaybackService._resolve_gift` считает права сам). Поэтому спрашиваем сервер:
      // отдаст — покажем видео, откажет — 403 откроет пэйволл уже по правде.
      // Выбор при этом не тратим (`useWeeklyPick=false`): его расход требует явного
      // согласия в шторке, а мы даже не знаем, цел ли он.
      if (auth === null) {
        await requestPlay(movie, false);
        return;
      }
      if (weeklyPickAvailable) {
        // А вот тут проверяем ДО: на кону неделя, и «попробуем — узнаем» означало бы риск
        // потратить её на отправку, которая не дойдёт.
        if (!botStarted) {
          haptic.warning();
          setBotStartOpen(true);
          return;
        }
        // Выбор не тратим здесь: сначала человек видит, что именно берёт и до какого
        // числа, и подтверждает. Тратит его уже `onAccept` шторки.
        haptic.light();
        setPickMovie(movie);
        setPickOpen(true);
        return;
      }
      haptic.warning();
      openPaywall(movie);
    },
    [
      auth,
      botStarted,
      hasAccess,
      dailyMovieId,
      weeklyMovieId,
      legacyGiftedMovieId,
      weeklyPickAvailable,
      requestPlay,
      openPaywall,
    ],
  );

  /**
   * Открыть карточку своего недельного фильма — из чужой карточки и из профиля.
   *
   * Тянем фильм с сервера, а не ищем в полках: выбранное кино могло уехать из «Жаңа
   * фильмдер» неделю назад, и в загруженном каталоге его может просто не быть.
   */
  const openWeeklyPicked = useCallback(() => {
    if (weeklyMovieId === null) return;
    haptic.light();
    setProfileOpen(false); // одна шторка за раз: карточка встаёт на место профиля
    api
      .getMovie(weeklyMovieId)
      .then(setSelected)
      .catch(() => setToast("Фильмді ашу мүмкін болмады. Байланысты тексеріңіз."));
  }, [weeklyMovieId]);

  const showPaymentDestination = useCallback(() => {
    setPaywallOpen(false);
    setSelected(paywallMovie);
    setProfileOpen(paywallMovie === null);
  }, [paywallMovie]);

  const handleProof = useCallback(async (proofStatus: UserStatus) => {
    const telegramId = auth?.telegram_id ?? getTelegramUser()?.id;
    const target = { movieId: paywallMovie?.id ?? null };
    if (telegramId != null) savePaymentReturn(telegramId, target);
    let fresh: Auth | null = null;
    try {
      fresh = await api.me();
    } catch {
      // Успешная загрузка чека уже вернула статус. Срок подтянется при возврате в Mini App.
    }
    const owner = fresh?.telegram_id ?? telegramId;
    const reviewing = (fresh?.status ?? proofStatus) === "pending_review";
    if (owner != null) {
      if (reviewing && owner !== telegramId) savePaymentReturn(owner, target);
      else if (!reviewing) clearPaymentReturn(owner);
    }
    if (fresh) {
      setAuth(fresh);
    } else {
      setAuth((prev) => prev && {
        ...prev,
        status: proofStatus,
        has_access: proofStatus === "active",
        expires_at: null,
      });
    }
    showPaymentDestination();
    if (reviewing) setToast("Чек қабылданды — тексерудеміз");
    else if (fresh?.has_access ?? (proofStatus === "active")) {
      setToast("Қолжетімділік ашылды! Көруге болады");
    } else {
      setToast("Чек расталмады. Қолдауға жазыңыз");
    }
  }, [auth?.telegram_id, paywallMovie, setAuth, showPaymentDestination]);

  const handlePaid = useCallback(async () => {
    try {
      const fresh = await api.auth("refresh");
      setAuth(fresh);
      if (fresh.has_access) clearPaymentReturn(fresh.telegram_id);
    } catch {
      /* обновим статус при следующем заходе */
    }
    showPaymentDestination();
    setToast("Төлем сәтті өтті!");
  }, [setAuth, showPaymentDestination]);

  return (
    // Провайдер избранного включаем только когда приложение готово: до авторизации
    // ручка отдала бы 401, а звёзды всё равно некуда рисовать.
    <FavoritesProvider enabled={phase === "ready"}>
    <WeeklyPickProvider movieId={weeklyMovieId} endsAt={weekEndsAt}>
    {/* Вёрстка рисовалась под телефон и «резиновая» на всю ширину: в Telegram Desktop,
        особенно в полноэкранном режиме, экран расползался на 1400+ px — три колонки
        каталога превращались в постеры в пол-экрана, а hero — в пустую широкую полосу.
        Колонка ограничена и центрирована: пропорции те же, что на телефоне, а лишнюю
        ширину разбирают брейкпоинты внутри (сетки дают больше колонок, hero — крупнее
        постер и заголовок). */}
    <div className="mx-auto min-h-screen w-full max-w-[1024px] bg-bg pb-[calc(72px+var(--safe-bottom))]">
      <TopBar status={status} onProfile={openProfile} />

      {phase === "ready" && tab === "home" && (
        <SearchBar value={search.query} onChange={search.setQuery} />
      )}
      {phase === "ready" && tab === "home" && status === "pending_review" && <StatusBanner />}

      {phase === "loading" && <HomeSkeleton />}
      {phase === "error" && <LoadError onRetry={reload} />}
      {phase === "no_telegram" && <NotInTelegram />}
      {phase === "session_expired" && <SessionExpired />}

      {phase === "ready" &&
        tab === "home" &&
        // Сбой поиска тоже открывает панель: на нём `results` = null, и без этого
        // условия юзер вместо объяснения увидел бы главную с полками — как будто поиск
        // и не запускался.
        (search.results !== null || search.failed ? (
          <>
            {search.suggestion && !search.searching && !search.failed && (
              <p className="px-4 pt-3 text-sm text-zinc-300" lang="ru">
                Возможно, вы имели в виду{" "}
                <button
                  type="button"
                  className="py-2 font-semibold text-blue-400 underline underline-offset-4"
                  onClick={() => search.setQuery(search.suggestion ?? search.query)}
                >
                  {search.suggestion}
                </button>?
              </p>
            )}
            <SearchResults
              query={search.query}
              results={search.results ?? []}
              searching={search.searching}
              failed={search.failed}
              onRetry={search.retry}
              onSelect={setSelected}
            />
          </>
        ) : shelves.length === 0 && !hero ? (
          <CatalogEmpty />
        ) : (
          <div className="pb-2">
            {hero && (
              <Hero
                movie={hero}
                freeUntil={heroFreeUntil}
                busy={watching}
                onSelect={setSelected}
                onWatch={handleWatch}
              />
            )}
            {showPromo && promo && <PromoBanner tariff={promo} onOpen={() => openPaywall(null)} />}
            {shelves.map((shelf) => (
              <Shelf key={shelf.key} shelf={shelf} onSelect={setSelected} />
            ))}
            {/* «Шақыр досыңды» — под полками: досмотревший главную уже знает, что советовать. */}
            <div className="px-4 pb-2">
              <InviteCard />
            </div>
          </div>
        ))}

      {phase === "ready" && tab === "catalog" && <CatalogView onSelect={setSelected} />}
      {phase === "ready" && tab === "favorites" && <FavoritesView onSelect={setSelected} />}

      {phase === "ready" && <TabBar tab={tab} onChange={setTab} />}

      <MovieSheet
        movie={selected}
        hasAccess={hasAccess}
        status={status}
        busy={watching}
        weeklyPickAvailable={weeklyPickAvailable}
        weeklyPicked={selected?.id === weeklyMovieId}
        legacyGifted={selected?.id === legacyGiftedMovieId}
        weekEndsAt={weekEndsAt}
        freeToday={selected?.id === dailyMovieId}
        onOpenWeeklyPick={weeklyMovieId === null ? null : openWeeklyPicked}
        onWatch={handleWatch}
        onClose={() => setSelected(null)}
      />
      <WeeklyPickSheet
        open={pickOpen}
        movie={pickMovie}
        endsAt={weekEndsAt}
        busy={watching}
        onAccept={(movie) => void requestPlay(movie, true)}
        onClose={() => setPickOpen(false)}
      />
      <ChannelGateSheet
        open={gateOpen}
        movie={pickMovie}
        channelUsername={channelUsername}
        busy={watching}
        onRetry={(movie) => void requestPlay(movie, true)}
        onClose={() => setGateOpen(false)}
      />
      <BotStartSheet open={botStartOpen} onClose={() => setBotStartOpen(false)} />
      <Paywall
        open={paywallOpen && !hasAccess}
        movie={paywallMovie}
        tariffs={tariffs}
        onClose={() => setPaywallOpen(false)}
        onPending={handleProof}
        onPaid={handlePaid}
        onError={setToast}
      />
      <ProfileSheet
        open={profileOpen}
        auth={auth}
        onClose={() => setProfileOpen(false)}
        onSubscribe={() => {
          setProfileOpen(false);
          openPaywall(null);
        }}
        onSupport={() => {
          setProfileOpen(false); // одна шторка за раз: профиль уступает место обращению
          setSupportOpen(true);
        }}
        onNotificationsChange={(enabled) =>
          setAuth((prev) => (prev ? { ...prev, notifications_enabled: enabled } : prev))
        }
        onOpenWeeklyPick={weeklyMovieId === null ? null : openWeeklyPicked}
      />
      <SupportSheet
        open={supportOpen}
        onClose={() => setSupportOpen(false)}
        onSent={setToast}
        onError={setToast}
      />
      <HandoffModal
        open={handoffOpen}
        gift={handoffGift}
        daily={handoffDaily}
        onClose={() => setHandoffOpen(false)}
      />
      {toast && <Toast message={toast} onDone={() => setToast(null)} />}
    </div>
    </WeeklyPickProvider>
    </FavoritesProvider>
  );
}

function SearchResults({
  query,
  results,
  searching,
  failed,
  onRetry,
  onSelect,
}: {
  query: string;
  results: Movie[];
  searching: boolean;
  failed: boolean;
  onRetry: () => void;
  onSelect: (m: Movie) => void;
}) {
  if (searching && results.length === 0) {
    return (
      <div className="grid grid-cols-3 gap-3 px-4 pt-4 sm:grid-cols-4 md:grid-cols-5 lg:grid-cols-6">
        {Array.from({ length: 6 }).map((_, i) => (
          <Skeleton key={i} className="aspect-[2/3] w-full" />
        ))}
      </div>
    );
  }
  // Сбой проверяем ДО «пусто»: иначе обрыв связи выглядел бы как «фильма нет».
  if (failed) return <SearchFailed onRetry={onRetry} />;
  if (results.length === 0) return <SearchEmpty query={query} />;
  return (
    <div className="grid grid-cols-3 gap-3 px-4 pt-4 sm:grid-cols-4 md:grid-cols-5 lg:grid-cols-6">
      {results.map((movie) => (
        <PosterCard key={movie.id} movie={movie} onSelect={onSelect} inShelf={false} />
      ))}
    </div>
  );
}
