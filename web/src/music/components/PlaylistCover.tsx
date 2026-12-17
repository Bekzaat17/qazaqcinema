import { artwork } from "../artwork";
import { coverGradient } from "../format";

export default function PlaylistCover({ seed, collectionKey, className = "h-full w-full" }: {
  seed: string; collectionKey?: string; className?: string;
}) {
  return (
    <div className={className} style={{ background: coverGradient(seed) }}>
      <img alt="" loading="lazy" decoding="async" className="h-full w-full object-cover"
        src={artwork(seed, collectionKey)} onError={e => { e.currentTarget.hidden = true; }} />
    </div>
  );
}
