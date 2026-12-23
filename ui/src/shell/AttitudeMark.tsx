/** The mark: an attitude indicator, the same drawing as public/favicon.svg in theme colours. */
export function AttitudeMark() {
  return (
    <svg className="brand__mark" viewBox="0 0 32 32" aria-hidden="true" focusable="false">
      <circle className="mark__dial" cx="16" cy="16" r="15" />
      <g transform="rotate(-14 16 16)">
        <path className="mark__sky" d="M3.04 17a13 13 0 0 1 25.92 0z" />
        <path className="mark__ground" d="M3.04 17a13 13 0 0 0 25.92 0z" />
        <path className="mark__horizon" d="M3 17h26" />
      </g>
      <path className="mark__halo" d="M8.5 20.5L16 15l7.5 5.5" />
      <path className="mark__wings" d="M8.5 20.5L16 15l7.5 5.5" />
    </svg>
  );
}
