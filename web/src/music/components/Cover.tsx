import { artwork } from "../artwork";
import { coverGradient } from "../format";

interface CoverProps {
  title: string;
  performer: string;
  className?: string;
  rounded?: string;
}

export default function Cover({ title, performer, className = "h-12 w-12", rounded = "rounded-xl" }: CoverProps) {
  const seed = performer + " " + title;
  return (
    <div aria-hidden="true" style={{ background: coverGradient(seed) }}
      className={`${className} ${rounded} shrink-0 overflow-hidden`}>
      <img alt="" key={seed} src={artwork(seed)} className="h-full w-full object-cover"
        loading="lazy" decoding="async" onError={e => { e.currentTarget.hidden = true; }} />
    </div>
  );
}
