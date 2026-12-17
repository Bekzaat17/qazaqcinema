import { useEffect, useRef } from "react";
import { LockKeyhole, Play } from "../ui-kit/adapters/icons";
import { mountOrb } from "./musicOrb";
import "./wave.css";

export function WaveMotion({ paused, locked, onOpen }: {
  paused: boolean; locked: boolean; onOpen: () => void;
}) {
  const ref = useRef<HTMLCanvasElement>(null);
  const orb = useRef<ReturnType<typeof mountOrb>>(undefined);
  useEffect(() => {
    if (ref.current) orb.current = mountOrb(ref.current);
    return () => orb.current?.dispose();
  }, []);
  useEffect(() => orb.current?.pause(paused), [paused]);
  return (
    <button className="qm-hero" onClick={onOpen}>
      <canvas className="qm-orb" ref={ref} aria-hidden="true" />
      <span className="block text-[28px] font-extrabold leading-tight tracking-tight">Менің толқыным</span>
      <span className="mt-4 inline-flex min-h-11 items-center gap-2 rounded-full bg-white px-6 text-sm font-bold text-black">
        {locked ? <><LockKeyhole size={15} /> Жазылу</> : <><Play size={16} fill="currentColor" /> Бастау</>}
      </span>
    </button>
  );
}
