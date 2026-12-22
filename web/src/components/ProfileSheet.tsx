// Профиль (👤): аватар + имя + карточка статуса подписки + тумблер рассылок + связь с поддержкой.

import { BadgeCheck, Bell, CalendarClock, ChevronRight, Clock, LifeBuoy, Sparkles, Ticket } from "../ui-kit/adapters/icons";
import { useEffect, useState } from "react";

import type { Auth } from "../lib/api";
import { api } from "../lib/api";
import { daysLeft, formatDate, initials } from "../lib/format";
import { getTelegramUser, haptic } from "../lib/telegram";
import { weekLeftLabel } from "../lib/week";
import Button from "../ui/Button";
import InviteCard from "./InviteCard";
import SubscriptionBenefits from "./SubscriptionBenefits";
import Sheet from "../ui/Sheet";

interface ProfileSheetProps {
  open: boolean;
  auth: Auth | null;
  onClose: () => void;
  onSubscribe: () => void;
  onSupport: () => void;
  onNotificationsChange: (enabled: boolean) => void;
  /** Открыть свой недельный фильм. null — выбор ещё не потрачен, открывать нечего. */
  onOpenWeeklyPick?: (() => void) | null;
}

export default function ProfileSheet({
  open,
  auth,
  onClose,
  onSubscribe,
  onSupport,
  onNotificationsChange,
  onOpenWeeklyPick,
}: ProfileSheetProps) {
  const tgUser = getTelegramUser();
  const name = tgUser ? [tgUser.first_name, tgUser.last_name].filter(Boolean).join(" ") : "Қонақ";
  const handle = tgUser?.username ? `@${tgUser.username}` : "";

  return (
    <Sheet open={open} onClose={onClose} labelledBy="profile-title">
      <div className="px-5 pb-2 pt-1">
        <div className="flex items-center gap-3.5">
          {tgUser?.photo_url ? (
            <img src={tgUser.photo_url} alt={name} className="h-14 w-14 rounded-full object-cover" />
          ) : (
            <div className="flex h-14 w-14 items-center justify-center rounded-full bg-brand/15 text-lg font-bold text-brand">
              {initials(name)}
            </div>
          )}
          <div className="min-w-0">
            <h2 id="profile-title" className="truncate text-lg font-bold text-text">
              {name}
            </h2>
            {handle && <p className="truncate text-sm text-faint">{handle}</p>}
          </div>
        </div>

        <div className="mt-5">
          <StatusCard auth={auth} onSubscribe={onSubscribe} />
        </div>

        {/* Недельный выбор — только тем, у кого нет подписки: у подписчика его не
            существует, и строка про него была бы шумом на пустом месте. */}
        {auth && !auth.has_access && onOpenWeeklyPick !== undefined && <WeeklyPickRow auth={auth} onOpen={onOpenWeeklyPick} />}

        {auth && (
          <div className="mt-3">
            <InviteCard />
          </div>
        )}

        {auth && (
          <div className="mt-3">
            <NotificationsToggle
              enabled={auth.notifications_enabled}
              onChange={onNotificationsChange}
            />
          </div>
        )}

        {/* Связь с админами — в профиле: сюда юзер и так идёт с вопросом «где моя подписка». */}
        <div className="mt-3">
          <button
            type="button"
            onClick={() => {
              haptic.light();
              onSupport();
            }}
            className="flex w-full items-center gap-3 rounded-2xl border border-border bg-elevated p-4 text-left"
          >
            <LifeBuoy size={20} className="shrink-0 text-brand" />
            <span className="min-w-0 flex-1 text-sm font-medium text-text">
              Қолдау қызметіне жазу
            </span>
            <ChevronRight size={18} className="shrink-0 text-faint" />
          </button>
        </div>
      </div>
    </Sheet>
  );
}

function NotificationsToggle({
  enabled,
  onChange,
}: {
  enabled: boolean;
  onChange: (enabled: boolean) => void;
}) {
  // Локальное состояние для оптимистичного переключения; синхронизируем, если auth обновился.
  const [on, setOn] = useState(enabled);
  const [saving, setSaving] = useState(false);
  useEffect(() => setOn(enabled), [enabled]);

  async function toggle() {
    if (saving) return;
    const next = !on;
    haptic.select();
    setOn(next); // оптимистично
    setSaving(true);
    try {
      await api.setNotifications(next);
      onChange(next); // поднимаем в App, чтобы переоткрытие показало актуальное
    } catch {
      setOn(!next); // откат
      haptic.error();
    } finally {
      setSaving(false);
    }
  }

  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      onClick={toggle}
      className="flex w-full items-center gap-3 rounded-2xl border border-border bg-elevated p-4 text-left"
    >
      <Bell size={20} className="shrink-0 text-brand" />
      <span className="min-w-0 flex-1 text-sm font-medium text-text">
        Жаңа фильмдер туралы хабарлау
      </span>
      <span
        className={`relative h-6 w-11 shrink-0 rounded-full transition-colors ${
          on ? "bg-brand" : "bg-border"
        }`}
      >
        <span
          className={`absolute top-0.5 h-5 w-5 rounded-full bg-white transition-transform ${
            on ? "translate-x-[22px]" : "translate-x-0.5"
          }`}
        />
      </span>
    </button>
  );
}

function WeeklyPickRow({ auth, onOpen }: { auth: Auth; onOpen: (() => void) | null }) {
  const left = weekLeftLabel(auth.week_ends_at);
  const taken = auth.weekly_movie_id !== null;
  const body = (
    <>
      <Ticket size={20} className={`shrink-0 ${taken ? "text-star" : "text-brand"}`} />
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium text-text">
          {taken ? "Апталық таңдауыңыз алынды" : "Апталық таңдауыңыз бос"}
        </p>
        <p className="mt-0.5 text-xs text-faint">
          {taken
            ? left || "Апта соңына дейін қарай аласыз"
            : "Кез келген фильмді таңдап, апта соңына дейін тегін көріңіз"}
        </p>
      </div>
    </>
  );
  const box =
    "mt-3 flex w-full items-center gap-3 rounded-2xl border border-border bg-elevated p-4 text-left";
  // Выбор потрачен → строка ведёт к самому фильму: профиль — второе место, где человек
  // о нём вспоминает, и упираться тут в тупик ему так же незачем, как в чужой карточке.
  if (!taken || !onOpen) return <div className={box}>{body}</div>;
  return (
    <button type="button" onClick={onOpen} className={box}>
      {body}
      <ChevronRight size={18} className="shrink-0 text-faint" />
    </button>
  );
}


function StatusCard({ auth, onSubscribe }: { auth: Auth | null; onSubscribe: () => void }) {
  if (auth?.has_access) {
    const left = daysLeft(auth.expires_at);
    return (
      <div className="rounded-2xl border border-success/20 bg-success/5 p-4">
        <div className="flex items-center gap-2 text-success">
          <BadgeCheck size={20} />
          <span className="font-semibold">Жазылым белсенді</span>
        </div>
        <SubscriptionBenefits />
        {auth.expires_at && (
          <>
            <p className="mt-3 text-3xl font-extrabold text-text tabular">
              {left} <span className="text-lg font-semibold text-muted">күн қалды</span>
            </p>
            <div className="mt-2 flex items-center gap-1.5 text-sm text-faint">
              <CalendarClock size={15} />
              <span>{formatDate(auth.expires_at)} дейін</span>
            </div>
          </>
        )}
      </div>
    );
  }

  if (auth?.status === "pending_review") {
    return (
      <div className="rounded-2xl border border-star/25 bg-star/10 p-4">
        <div className="flex items-center gap-2 text-star">
          <Clock size={20} />
          <span className="font-semibold">Чек тексерілуде</span>
        </div>
        <p className="mt-2 text-sm text-muted">Төлеміңізді тексеріп жатырмыз — жақын арада хабарласамыз.</p>
      </div>
    );
  }

  // new / expired — предлагаем оформить.
  return (
    <div className="rounded-2xl border border-border bg-elevated p-4">
      <div className="flex items-center gap-2 text-muted">
        <Sparkles size={20} className="text-brand" />
        <span className="font-semibold text-text">Жазылым жоқ</span>
      </div>
      <SubscriptionBenefits />
      <div className="mt-4"><Button onClick={onSubscribe}>Жазылу</Button></div>
    </div>
  );
}
