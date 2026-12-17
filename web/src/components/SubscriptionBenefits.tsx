import { Clapperboard, Headphones } from "../ui-kit/adapters/icons";

export default function SubscriptionBenefits() {
  return (
    <div className="mt-2 space-y-1 text-[13px] leading-5 text-muted">
      <p className="flex items-center gap-2">
        <Clapperboard size={15} className="shrink-0 text-brand" />
        Қазақша фильмдер мен аниме
      </p>
      <p className="flex items-center gap-2">
        <Headphones size={15} className="shrink-0 text-music" />
        Жеке радио мен ән ұсыныстары
      </p>
    </div>
  );
}
