import { useRef, useState, type CSSProperties } from "react";
import { file } from "../api";
import { day } from "../format";
import type { Chip } from "../types";
import { Icon } from "./ui";

/** The picture itself, without the caption that is drawn below it for reports and mails. */
export function ChipPicture({ chip, alt, square }: {
  chip: Chip | null; alt: string; square?: boolean;
}) {
  const [broken, setBroken] = useState(false);
  if (!chip || broken)
    return <div className="chip none"><Icon name="image" size={22} /><span>No picture</span></div>;
  const [w, h] = chip.size ?? [1, 1];
  return (
    <div className="chip" style={{ aspectRatio: square || !chip.size ? "1" : `${w} / ${h}` }}>
      <img src={file(chip.id)} alt={alt} loading="lazy" decoding="async" draggable={false}
           onError={() => setBroken(true)} />
    </div>
  );
}

/** Before and after on top of each other, with a line to drag between them. Both were drawn
 *  with the same colours; stretched one by one they would show changes that are not there. */
export function Compare({ before, after, labels, ratio, alt }: {
  before: string; after: string; labels: [string, string]; ratio?: number; alt: string;
}) {
  const [at, setAt] = useState(50);
  const [dragging, setDragging] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const handle = useRef<HTMLDivElement>(null);
  const move = (x: number) => {
    const r = box.current!.getBoundingClientRect();
    setAt(Math.min(100, Math.max(0, ((x - r.left) / r.width) * 100)));
  };
  const style = { "--at": `${at}%`, aspectRatio: ratio } as CSSProperties;
  return (
    <div ref={box} className={`compare${dragging ? " dragging" : ""}`} style={style}
         onPointerDown={(e) => {
           if (e.button) return;
           e.currentTarget.setPointerCapture(e.pointerId);
           setDragging(true);
           move(e.clientX);
           handle.current?.focus({ preventScroll: true });
         }}
         onPointerMove={(e) => { if (dragging) move(e.clientX); }}
         onPointerUp={() => setDragging(false)}
         onPointerCancel={() => setDragging(false)}>
      <img src={after} alt={`${alt}, ${labels[1]}`} draggable={false} />
      <img className="over" src={before} alt={`${alt}, ${labels[0]}`} draggable={false} />
      <span className="label left">{labels[0]}</span>
      <span className="label right">{labels[1]}</span>
      <div ref={handle} className="handle" role="slider" tabIndex={0}
           aria-label="Line between before and after" aria-valuemin={0} aria-valuemax={100}
           aria-valuenow={Math.round(at)}
           aria-valuetext={`${Math.round(at)}% before, ${100 - Math.round(at)}% after`}
           onKeyDown={(e) => {
             const to = { ArrowLeft: at - 4, ArrowRight: at + 4, Home: 0, End: 100 }[e.key];
             if (to === undefined) return;
             e.preventDefault();
             setAt(Math.min(100, Math.max(0, to)));
           }}>
        <span className="grip"><Icon name="compare" size={20} /></span>
      </div>
    </div>
  );
}

export const chipLabel = (name: string, chip: Chip | null) =>
  chip?.taken ? `${name} · ${day(chip.taken)}` : name;

/** What the colours of a picture mean, and the exact range that was drawn. */
export function colours(about: string): { plain: string; scale: string } {
  const [, plain, scale] = about.match(/^(.*?), ((?:reflectance|V[VH]) .*)$/) ?? [, about, ""];
  return { plain: plain!, scale: scale! };
}
