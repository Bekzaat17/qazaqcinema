// Пэйволл (bottom sheet): выбор тарифа → способ оплаты. Kaspi первым/акцентным (ручной чек),
// Telegram Stars вторым (мгновенно). Оплата активирует подписку на бэке (Фазы 6–8).

import { ChevronLeft, CreditCard, Check, Copy, ExternalLink, ShieldCheck, Star, Upload } from "../ui-kit/adapters/icons";
import { useMemo, useRef, useState } from "react";

import { ApiError, api, type Movie, type Tariff, type UserStatus } from "../lib/api";
import { perDay, promoTariff, tenge, untilLabel } from "../lib/format";
import { haptic, openInvoice, openLink } from "../lib/telegram";
import Button from "../ui/Button";
import SubscriptionBenefits from "./SubscriptionBenefits";
import Sheet from "../ui/Sheet";

/** Реквизиты Kaspi из /initiate: любое поле может быть null → способ скрыт. */
type KaspiInit = {
  number: string | null;
  name: string | null;
  link: string | null;
  /** Сумма уже вписана в ссылку — вводить руками не нужно. */
  amountFixed: boolean;
};

// Сколько людей уже пользуются кинотеатром — округлено вниз, чтобы не устаревало вверх.
const SOCIAL_PROOF = "5 000+ адам QazaqCinema-ны қолданады";

interface PaywallProps {
  open: boolean;
  movie: Movie | null;
  heading?: string;
  tariffs: Tariff[];
  onClose: () => void;
  /** Kaspi: чек принят. Статус приходит с сервера — обычно доступ открыт сразу. */
  onPending: (status: UserStatus) => Promise<void>;
  /** Stars: оплата прошла → обновляем доступ. */
  onPaid: () => Promise<void>;
  onError: (msg: string) => void;
}

export default function Paywall({ open, movie, heading, tariffs, onClose, onPending, onPaid, onError }: PaywallProps) {
  const [selected, setSelected] = useState<string>("");
  const [step, setStep] = useState<"choose" | "kaspi">("choose");
  const [kaspi, setKaspi] = useState<KaspiInit | null>(null);
  const [loading, setLoading] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  // Тариф по умолчанию — акция, затем помесячный (recurring), иначе первый.
  const slug = useMemo(() => {
    if (selected && tariffs.some((t) => t.slug === selected)) return selected;
    return (
      promoTariff(tariffs)?.slug ?? tariffs.find((t) => t.recurring)?.slug ?? tariffs[0]?.slug ?? ""
    );
  }, [selected, tariffs]);
  const current = tariffs.find((t) => t.slug === slug);

  function reset() {
    setStep("choose");
    setKaspi(null);
    setLoading(false);
  }

  function handleClose() {
    reset();
    onClose();
  }

  async function startKaspi() {
    haptic.medium();
    setLoading(true);
    try {
      const init = await api.initiatePayment(slug, "kaspi");
      setKaspi({
        number: init.kaspi_number,
        name: init.kaspi_name,
        link: init.kaspi_link,
        amountFixed: init.kaspi_amount_fixed,
      });
      setStep("kaspi");
    } catch {
      onError("Төлемді бастау мүмкін болмады");
    } finally {
      setLoading(false);
    }
  }

  async function startStars() {
    haptic.medium();
    setLoading(true);
    try {
      const init = await api.initiatePayment(slug, "stars");
      if (!init.invoice_url) throw new Error("no invoice");
      const status = await openInvoice(init.invoice_url);
      if (status === "paid") {
        haptic.success();
        await onPaid();
        reset();
      } else if (status === "failed") {
        onError("Төлем өтпеді");
      }
      // cancelled/pending — тихо
    } catch {
      onError("Stars төлемін ашу мүмкін болмады");
    } finally {
      setLoading(false);
    }
  }

  async function uploadProof(file: File) {
    setLoading(true);
    try {
      const accepted = await api.submitProof(slug, file);
      haptic.success();
      await onPending(accepted.status);
      reset();
    } catch (e) {
      if (e instanceof ApiError && e.code === "subscription_active") {
        await onPending("active");
        reset();
        return;
      }
      let msg = "Чекті жіберу мүмкін болмады";
      if (e instanceof ApiError && e.status === 413) msg = "Файл тым үлкен";
      else if (e instanceof ApiError && e.status === 415) msg = "Тек сурет немесе PDF";
      onError(msg);
    } finally {
      setLoading(false);
    }
  }

  return (
    <Sheet open={open} onClose={handleClose} labelledBy="paywall-title">
      <div className="px-5 pb-3 pt-1">
        {step === "choose" ? (
          <>
            <h2 id="paywall-title" className="text-xl font-extrabold tracking-tight text-text">
              {movie ? `«${movie.title_kk}» көру үшін` : heading ?? "Жазылым рәсімдеу"}
            </h2>
            <p className="mt-1 text-sm text-muted">{SOCIAL_PROOF}</p>
            <SubscriptionBenefits />

            <div className="mt-4 flex flex-col gap-2.5">
              {tariffs.map((t) => (
                <TariffCard key={t.slug} tariff={t} active={t.slug === slug} onSelect={() => {
                  haptic.select();
                  setSelected(t.slug);
                }} />
              ))}
            </div>

            <div className="mt-5">
              <Button variant="kaspi" loading={loading} onClick={startKaspi}>
                <CreditCard size={18} />
                Kaspi арқылы төлеу · {current ? tenge(current.price_kzt) : ""}
              </Button>
            </div>
            <p className="mt-3 flex items-center justify-center gap-1.5 text-xs text-faint">
              <ShieldCheck size={13} />
              Чекті жүктеңіз — қолжетімділік бірден ашылады
            </p>
            {/* Stars — запасной путь мелкой ссылкой: им почти не платят (Kaspi в Казахстане
                у всех), а вторая крупная кнопка отвлекала от основной. У акции Stars нет:
                авто-подписка Stars продлевала бы акционную цену вечно. */}
            {current && current.price_xtr > 0 && (
              <button
                onClick={startStars}
                disabled={loading}
                className="mx-auto mt-2 flex items-center gap-1 text-xs text-muted underline-offset-2 active:text-text"
              >
                <Star size={12} className="fill-star" />
                Шетелден бе? Telegram Stars · {current.price_xtr}
              </button>
            )}
          </>
        ) : (
          <KaspiStep
            number={kaspi?.number ?? null}
            name={kaspi?.name ?? null}
            link={kaspi?.link ?? null}
            amountFixed={kaspi?.amountFixed ?? false}
            amountLabel={current ? tenge(current.price_kzt) : ""}
            amountRaw={current?.price_kzt ?? 0}
            loading={loading}
            onBack={() => setStep("choose")}
            onPick={() => fileRef.current?.click()}
          />
        )}
      </div>

      <input
        ref={fileRef}
        type="file"
        accept="image/*,application/pdf"
        hidden
        onChange={(e) => {
          const file = e.target.files?.[0];
          e.target.value = "";
          if (file) void uploadProof(file);
        }}
      />
    </Sheet>
  );
}

function TariffCard({ tariff, active, onSelect }: { tariff: Tariff; active: boolean; onSelect: () => void }) {
  const best = tariff.days >= 30;
  const promo = tariff.full_price_kzt !== null;
  return (
    <button
      onClick={onSelect}
      className={`relative flex items-center justify-between rounded-2xl border p-4 text-left transition-colors ${
        active ? "border-brand bg-brand/10" : "border-border bg-elevated"
      }`}
    >
      <div>
        <p className="font-semibold text-text">{tariff.title_kk}</p>
        {best && (
          <p className="mt-0.5 text-xs text-brand">
            {perDay(tariff.price_kzt, tariff.days)}
            {promo && tariff.available_until && ` · ${untilLabel(tariff.available_until)}`}
          </p>
        )}
      </div>
      <div className="flex items-center gap-3">
        <span className="flex flex-col items-end leading-tight">
          {promo && (
            <span className="text-xs text-faint line-through tabular">
              {tenge(tariff.full_price_kzt ?? 0)}
            </span>
          )}
          <span className="text-lg font-bold text-text tabular">{tenge(tariff.price_kzt)}</span>
        </span>
        <span
          className={`flex h-5 w-5 items-center justify-center rounded-full border-2 ${
            active ? "border-brand bg-brand" : "border-faint"
          }`}
        >
          {active && <Check size={12} className="text-white" strokeWidth={3} />}
        </span>
      </div>
      {best && (
        <span className="absolute -top-2 right-4 rounded-full bg-brand px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-white">
          {promo ? "Жаңа жылдық баға" : "Ең тиімді"}
        </span>
      )}
    </button>
  );
}

function KaspiStep({
  number,
  name,
  link,
  amountFixed,
  amountLabel,
  amountRaw,
  loading,
  onBack,
  onPick,
}: {
  number: string | null;
  name: string | null;
  link: string | null;
  amountFixed: boolean;
  amountLabel: string;
  amountRaw: number;
  loading: boolean;
  onBack: () => void;
  onPick: () => void;
}) {
  // Какой из блоков (число/номер) сейчас скопирован — общий индикатор на оба.
  const [copied, setCopied] = useState<"amount" | "number" | null>(null);

  async function copy(value: string, key: "amount" | "number") {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(key);
      haptic.success();
      setTimeout(() => setCopied((c) => (c === key ? null : c)), 1600);
    } catch {
      /* clipboard недоступен — значение и так на экране */
    }
  }

  return (
    <>
      <button onClick={onBack} className="mb-1 -ml-1 flex items-center gap-1 text-sm text-muted active:text-text">
        <ChevronLeft size={18} />
        Артқа
      </button>
      <h2 className="text-xl font-extrabold tracking-tight text-text">Kaspi арқылы төлеу</h2>
      <p className="mt-1 text-sm text-muted">
        Төлеп, чекті (сурет не PDF) осында жүктеңіз — қолжетімділік бірден ашылады.
      </p>

      {/* Сумма крупно + «Көшіру» — удобно вставить в поле оплаты Kaspi. */}
      <div className="mt-4 rounded-2xl border border-border bg-elevated p-4">
        <p className="text-xs text-faint">Төлем сомасы</p>
        <div className="mt-1 flex items-center justify-between gap-3">
          <span className="text-3xl font-extrabold text-text tabular">{amountLabel}</span>
          <CopyButton copied={copied === "amount"} onClick={() => copy(String(amountRaw), "amount")} />
        </div>
        {/* Самая частая причина отказа — сумма меньше тарифа: в общей ссылке Kaspi её
            вводят руками. Ссылка с вписанной суммой эту ошибку исключает. */}
        <p className={`mt-2 text-xs ${amountFixed && link ? "text-faint" : "text-gold"}`}>
          {amountFixed && link
            ? "Сома сілтемеге енгізілген — тек растаңыз."
            : `Сомасын дәл ${amountLabel} енгізіңіз — аз сома түссе, чек расталмайды.`}
        </p>
      </div>

      {/* Оплата по ссылке (Kaspi Pay) — показываем, если задан PAY_KASPI_LINK. */}
      {link && (
        <div className="mt-4">
          <Button
            variant="kaspi"
            onClick={() => {
              haptic.light();
              openLink(link);
            }}
          >
            <ExternalLink size={18} />
            Kaspi-ге өту
          </Button>
        </div>
      )}

      {/* «немесе» — только когда доступны оба способа (ссылка и номер). */}
      {link && number && (
        <div className="my-4 flex items-center gap-3 text-xs text-faint">
          <span className="h-px flex-1 bg-border" />
          немесе
          <span className="h-px flex-1 bg-border" />
        </div>
      )}

      {/* Перевод по номеру — показываем, если задан PAY_KASPI_NUMBER. */}
      {number && (
        <div className={`rounded-2xl border border-border bg-elevated p-4 ${link ? "" : "mt-4"}`}>
          <p className="text-xs text-faint">Аудару нөмірі</p>
          <div className="mt-1 flex items-center justify-between gap-3">
            <span className="text-lg font-bold text-text tabular">{number}</span>
            <CopyButton copied={copied === "number"} onClick={() => copy(number, "number")} />
          </div>
          {name && <p className="mt-1 text-sm text-muted">{name}</p>}
        </div>
      )}

      <div className="mt-5">
        <Button loading={loading} onClick={onPick}>
          <Upload size={18} />
          Чекті жүктеу
        </Button>
      </div>
    </>
  );
}

function CopyButton({ copied, onClick }: { copied: boolean; onClick: () => void }) {
  return (
    <button
      onClick={onClick}
      className="flex shrink-0 items-center gap-1.5 rounded-xl border border-border bg-surface px-3 py-1.5 text-sm font-medium text-brand active:bg-surface-2"
    >
      {copied ? <Check size={15} /> : <Copy size={15} />}
      {copied ? "Көшірілді" : "Көшіру"}
    </button>
  );
}
