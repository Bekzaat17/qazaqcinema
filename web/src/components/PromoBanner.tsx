// Плашка акции на главной: видна только тем, кому акция сейчас продаётся (бэк отдаёт её в
// витрине тарифов в срок и один раз на человека) и у кого нет доступа. Тап — пэйволл,
// где акция уже выбрана по умолчанию.

import { Gift } from "../ui-kit/adapters/icons";

import type { Tariff } from "../lib/api";
import { tenge, untilLabel } from "../lib/format";

export default function PromoBanner({ tariff, onOpen }: { tariff: Tariff; onOpen: () => void }) {
  return (
    <button
      onClick={onOpen}
      className="mx-4 mt-4 flex w-[calc(100%-2rem)] items-center gap-3 rounded-2xl border border-brand/40 bg-brand/10 p-4 text-left active:bg-brand/20"
    >
      <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-brand text-white">
        <Gift size={20} />
      </span>
      <span className="min-w-0 flex-1">
        <span className="block text-sm font-bold text-text">
          Жаңа жылдық ұсыныс: {tariff.title_kk} — {tenge(tariff.price_kzt)}
          {tariff.full_price_kzt !== null && (
            <span className="ml-1.5 text-xs font-normal text-faint line-through tabular">
              {tenge(tariff.full_price_kzt)}
            </span>
          )}
        </span>
        <span className="mt-0.5 block text-xs text-muted">
          Барлық фильмдер шексіз
          {tariff.available_until ? ` · ${untilLabel(tariff.available_until)}` : ""}
        </span>
      </span>
      <span className="shrink-0 rounded-full bg-brand px-3 py-1.5 text-xs font-bold text-white">
        Жазылу
      </span>
    </button>
  );
}
