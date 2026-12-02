export function LogoMark({ size = 28 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden="true" className="shrink-0">
      <rect width="32" height="32" rx="8" fill="#1644a0" />
      <path
        d="M8.5 8h6.7a8 8 0 0 1 0 16H8.5V8Z"
        fill="none"
        stroke="#fff"
        strokeWidth="2"
        strokeLinejoin="round"
      />
      <path
        d="m13 16 2.6 2.6 6.6-7.4"
        fill="none"
        stroke="#7de9ff"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

export function Logo() {
  return (
    <span className="flex items-center gap-2.5">
      <LogoMark />
      <span className="sr-only text-[15px] font-semibold tracking-tight text-ink sm:not-sr-only">
        DhruboBid AI
      </span>
    </span>
  );
}
