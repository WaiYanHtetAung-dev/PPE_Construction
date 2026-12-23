import { useId } from "react";

/**
 * Brand mark: three interlaced wave strokes forming an eye / flowing "D" ribbon.
 * Orange-to-yellow gradient on transparent background — no wordmark.
 */
export function BrandMark({
  size = 28,
  className,
}: {
  size?: number;
  className?: string;
}) {
  const uid = useId().replace(/[^a-zA-Z0-9_-]/g, "");
  const topId = `bm-top-${uid}`;
  const midId = `bm-mid-${uid}`;
  const lowId = `bm-low-${uid}`;

  return (
    <svg
      width={Math.round(size * 1.65)}
      height={size}
      viewBox="0 0 66 40"
      fill="none"
      className={className}
      aria-hidden="true"
      focusable="false"
    >
      <defs>
        <linearGradient id={topId} x1="3" y1="8" x2="63" y2="22" gradientUnits="userSpaceOnUse">
          <stop stopColor="#ffe9a8" />
          <stop offset="0.5" stopColor="#ffc44d" />
          <stop offset="1" stopColor="#ff9f1a" />
        </linearGradient>
        <linearGradient id={midId} x1="3" y1="22" x2="63" y2="22" gradientUnits="userSpaceOnUse">
          <stop stopColor="#ffd166" />
          <stop offset="0.55" stopColor="#ffb020" />
          <stop offset="1" stopColor="#ff8a00" />
        </linearGradient>
        <linearGradient id={lowId} x1="3" y1="22" x2="63" y2="32" gradientUnits="userSpaceOnUse">
          <stop stopColor="#ffb020" />
          <stop offset="0.6" stopColor="#f08c00" />
          <stop offset="1" stopColor="#c2620a" />
        </linearGradient>
      </defs>
      {/* upper wave — large hump */}
      <path
        d="M3 22C9.5 12.6 20.4 5.2 33 5.2c12.2 0 21.4 7.6 30 16.8"
        stroke={`url(#${topId})`}
        strokeWidth="2.7"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      {/* middle wave — gentle sine through the core */}
      <path
        d="M3 22c6.2-5.2 13.2-6.8 20.4-3.4 7.4 3.4 15 6.6 23.8 4.9 6-.95 11.2-2.4 15.8-1.5"
        stroke={`url(#${midId})`}
        strokeWidth="2.7"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      {/* lower wave — large trough */}
      <path
        d="M63 22c-8.6 9.2-17.8 16.8-30 16.8-12.6 0-23.5-7.4-30-16.8"
        stroke={`url(#${lowId})`}
        strokeWidth="2.7"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}
