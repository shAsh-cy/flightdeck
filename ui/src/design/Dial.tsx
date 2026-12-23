export type DialReading = "sweeping" | "empty" | "crossed" | "flagged" | "caution";

const TICKS = Array.from({ length: 9 }, (_, i) => -120 + i * 30);

function Tick({ angle }: { angle: number }) {
  return <path d="M44 11v5" transform={`rotate(${String(angle)} 44 44)`} />;
}

function Reading({ reading }: { reading: DialReading }) {
  switch (reading) {
    case "sweeping":
      return <g className="state__dial-sweep"><path className="state__dial-needle" d="M44 48V20" /></g>;
    case "crossed":
      return <path className="state__dial-mark" d="M20 20l48 48M68 20L20 68" />;
    case "flagged":
      return (
        <>
          <path className="state__dial-needle" d="M44 48V20" transform="rotate(-120 44 44)" />
          <path className="state__dial-flag" d="M52 38h16v12H52z" />
        </>
      );
    case "caution":
      return <path className="state__dial-mark" d="M44 28l17 30H27zM44 39v8M44 52.5v.5" />;
    default:
      return <circle cx="44" cy="44" r="3" />;
  }
}

/** The instrument drawn beside a state's words: warming up, blank, crossed out, flagged off, or caution. */
export function Dial({ reading }: { reading: DialReading }) {
  return (
    <svg className="state__dial" viewBox="0 0 88 88" aria-hidden="true" focusable="false">
      <circle className="state__dial-face" cx="44" cy="44" r="42" />
      <g className="state__dial-ticks">{TICKS.map((angle) => <Tick key={angle} angle={angle} />)}</g>
      <Reading reading={reading} />
    </svg>
  );
}
