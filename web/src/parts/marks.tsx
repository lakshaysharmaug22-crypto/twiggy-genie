// Small drawn pieces used all over the app.

import { useId } from "react";
import type { VegType } from "../api";

/** A curry-leaf twig: Twiggy's mark. */
export function Sprig({ size = 28 }: { size?: number }) {
  return (
    <svg className="sprig" width={size} height={size} viewBox="0 0 32 32" aria-hidden="true">
      <path d="M16 4c3 2 4.300 5 3.400 8.400L16 14l-3.400-1.600C11.700 9 13 6 16 4Z" />
      <path d="M15 17.500C11.500 18.600 8.600 17.700 6.500 15c2.500-2.200 5.500-2.700 8.500-1.200Z" />
      <path d="M17 17.500c3.500 1.100 6.400.2 8.500-2.500-2.500-2.200-5.500-2.700-8.500-1.200Z" />
      <path d="M15 24.300c-3.300 1.100-6.100.3-8.100-2.200 2.400-2.100 5.200-2.600 8.100-1.200Z" />
      <path d="M17 24.300c3.300 1.100 6.100.3 8.100-2.200-2.400-2.100-5.200-2.600-8.100-1.200Z" />
      <path d="M15.200 13h1.600v16h-1.600z" />
    </svg>
  );
}

export function Wordmark() {
  return (
    <span className="wordmark">
      <Sprig />
      Twiggy Genie
    </span>
  );
}

const VEG_NAMES = { veg: "Vegetarian", egg: "Contains egg", nonveg: "Non-vegetarian" };

/** The mark every packaged food in India carries: a dot in a square, or a triangle when it is not vegetarian. */
export function VegMark({ type }: { type: VegType }) {
  return (
    <svg className={`veg-mark veg-mark-${type}`} width="15" height="15" viewBox="0 0 16 16" role="img">
      <title>{VEG_NAMES[type]}</title>
      <rect x="1" y="1" width="14" height="14" rx="2" fill="none" strokeWidth="1.800" />
      {type === "nonveg" ? <path d="M8 4.200 12 11.400H4Z" /> : <circle cx="8" cy="8" r="3.300" />}
    </svg>
  );
}

/** Spice level as chillies: the dataset goes from 0 to 5. */
export function Spice({ level }: { level: number }) {
  if (level === 0) return <span className="spice">not spicy</span>;
  return (
    <span className="spice" role="img" aria-label={`Spice level ${level} of 5`}>
      {Array.from({ length: 5 }, (_, i) => (
        <svg key={i} className={i < level ? "hot" : ""} width="9" height="14" viewBox="0 0 10 16" aria-hidden="true">
          <path d="M5.500 3.200C8.800 3.600 9.800 6 9 8.800 8.200 12 5.600 14.800 1 15.600 3.600 13.200 3.200 10.800 2.800 8.400 2.300 5.600 3.300 3.200 5.500 3.200Z" />
          <path d="M5.300 3.400C5.200 2.200 5.900 1 7.300.6" fill="none" stroke="currentColor" strokeWidth="1.200" />
        </svg>
      ))}
    </span>
  );
}

/** A banana leaf seen from close up. Food is served on it, so the bill lies on it too. */
export function Leaf() {
  const id = useId();
  const veins = [];
  for (let i = -6; i < 46; i++) {
    const x = i * 26;
    veins.push(<path key={`u${i}`} d={`M${x} 300C${x + 60} 200 ${x + 150} 90 ${x + 280} -40`} />);
    veins.push(<path key={`d${i}`} d={`M${x} 312C${x + 70} 420 ${x + 170} 540 ${x + 310} 680`} />);
  }
  return (
    <svg className="leaf" viewBox="0 0 1000 620" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
      <defs>
        <linearGradient id={id} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#0e4a33" />
          <stop offset="0.480" stopColor="#1b6d49" />
          <stop offset="0.500" stopColor="#0f5038" />
          <stop offset="1" stopColor="#0b3b2a" />
        </linearGradient>
      </defs>
      <rect width="1000" height="620" fill={`url(#${id})`} />
      <g className="leaf-veins">{veins}</g>
      <path className="leaf-rib" d="M-20 306C300 296 700 300 1020 310" />
    </svg>
  );
}
