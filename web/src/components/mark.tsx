/** Klinto's mark: three shelf slots, the middle one empty (a stockout), in orange. */
export function Mark({ size = 28, tone = "orange" }: { size?: number; tone?: "orange" | "light" }) {
  const fill = tone === "orange" ? "#FF6B2C" : "#F4F4F1";
  return (
    <svg width={size} height={size} viewBox="0 0 28 28" aria-hidden className="shrink-0">
      <rect x="2" y="7" width="7" height="14" rx="2" fill={fill} />
      <rect x="10.75" y="7" width="6.5" height="14" rx="2" fill="none" stroke={fill} strokeWidth="1.5" strokeDasharray="2.2 2.2" />
      <rect x="19" y="7" width="7" height="14" rx="2" fill={fill} />
    </svg>
  );
}
