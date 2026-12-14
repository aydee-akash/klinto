// A paper plane flying through clouds while the simulator fast-forwards. Drawn here in the Klinto
// colours (after a paper-plane loader the user liked); styles in globals.css (.plane-loader).
const CLOUD = "M14,26 a12,12 0 0 1 4,-23 a16,16 0 0 1 29,4 a11,11 0 0 1 3,19 z";

export function PlaneLoader({ label }: { label: string }) {
  return (
    <div role="status" className="flex flex-col items-center gap-6">
      <svg viewBox="0 0 240 130" className="plane-loader h-[130px] w-[240px]" aria-hidden>
        {/* Clouds behind the plane, drifting past */}
        <g transform="translate(0 6) scale(0.8)">
          <path d={CLOUD} className="pl-cloud pl-cloud-back" />
        </g>
        <g transform="translate(0 84) scale(0.7)">
          <path d={CLOUD} className="pl-cloud pl-cloud-back pl-late" />
        </g>
        {/* Speed lines trailing the plane */}
        <g className="pl-lines" stroke="#161616" strokeWidth="2" strokeLinecap="round">
          <line x1="22" y1="58" x2="52" y2="58" />
          <line x1="10" y1="72" x2="44" y2="72" />
          <line x1="30" y1="86" x2="56" y2="86" />
        </g>
        <g className="pl-plane">
          <g transform="translate(62 34) scale(0.46)">
            <polygon points="0,0 327,12 52,58" fill="#FF8A57" />
            <polygon points="52,58 327,12 145,170 95,88" fill="#FF6B2C" />
            <polygon points="45,62 95,88 45,132" fill="#C9501E" />
          </g>
        </g>
        {/* One cloud in front, so the plane flies through */}
        <g transform="translate(0 96)">
          <path d={CLOUD} className="pl-cloud pl-cloud-front" />
        </g>
      </svg>
      <p className="text-[15px] text-muted-foreground">{label}</p>
    </div>
  );
}
