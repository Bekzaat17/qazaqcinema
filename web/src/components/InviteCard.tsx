// «Шақыр досыңды»: личная ссылка в бота. Друг посмотрел первый фильм — обоим по сутки.
// Делимся через нативный экран Telegram «Поделиться» — без копирования и ручного поиска чата.

import { Check, Gift, Share2 } from "../ui-kit/adapters/icons";
import { useEffect, useState } from "react";

import { api, type Referral } from "../lib/api";
import { haptic, openTelegramLink } from "../lib/telegram";

const SHARE_TEXT = "Қазақша дубляжбен мультфильмдер мен аниме — осы ботта 🎬 Бірінші фильм тегін!";

export default function InviteCard() {
  const [referral, setReferral] = useState<Referral | null>(null);

  useEffect(() => {
    let alive = true;
    api
      .referral()
      .then((r) => alive && setReferral(r))
      .catch(() => {
        /* без ссылки карточку просто не показываем */
      });
    return () => {
      alive = false;
    };
  }, []);

  if (!referral) return null;

  function share() {
    if (!referral) return;
    haptic.medium();
    const params = new URLSearchParams({ url: referral.link, text: SHARE_TEXT });
    openTelegramLink(`https://t.me/share/url?${params.toString()}`);
  }

  return (
    <div className="rounded-2xl border border-brand/40 bg-brand/10 p-4">
      <div className="flex items-start gap-3">
        <Gift size={22} className="mt-0.5 shrink-0 text-brand" />
        <div className="min-w-0 flex-1">
          <p className="text-sm font-semibold text-text">Досыңды шақыр — екеуіңе 1 күн тегін</p>
          <p className="mt-0.5 text-xs text-muted">
            Дос сілтеме арқылы кіріп, алғашқы фильмін көрсе — сізге де, оған да бір тәулік сыйлық.
          </p>
          {referral.invited > 0 && (
            <p className="mt-1.5 flex items-center gap-1 text-xs text-success">
              <Check size={13} />
              Шақырылғандар: {referral.invited} · сыйлық: {referral.rewarded}
            </p>
          )}
        </div>
      </div>
      <button
        type="button"
        onClick={share}
        className="mt-3 flex w-full items-center justify-center gap-2 rounded-xl bg-brand py-2.5 text-sm font-semibold text-white active:bg-brand-600"
      >
        <Share2 size={16} />
        Досқа жіберу
      </button>
    </div>
  );
}
