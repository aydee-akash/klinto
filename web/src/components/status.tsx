import { Ban, CircleCheck, Hourglass, PackageX } from "lucide-react";
import type { Status } from "@/lib/api";
import { cn } from "@/lib/utils";

/**
 * Status colours on paper (validated light, surface #EEEEEC): fine blue, at risk amber (always
 * outlined, as it sits below 3:1), out red-orange. "Orders failing" is the same red, drawn hollow.
 */
export const STATUS: Record<
  Status,
  { label: string; text: string; bg: string; hex: [number, number, number]; Icon: typeof CircleCheck }
> = {
  fine: { label: "Fine", text: "text-fine", bg: "bg-fine", hex: [47, 134, 214], Icon: CircleCheck },
  at_risk: { label: "At risk", text: "text-risk", bg: "bg-risk", hex: [201, 164, 0], Icon: Hourglass },
  out: { label: "Out of stock", text: "text-out", bg: "bg-out", hex: [223, 74, 34], Icon: PackageX },
  failing: { label: "Orders failing", text: "text-failing", bg: "bg-failing", hex: [223, 74, 34], Icon: Ban },
};

/** Status is never colour alone: icon + word, coloured icon, text in ink. */
export function StatusMark({
  status,
  label,
  className,
}: {
  status: Status;
  label?: string;
  className?: string;
}) {
  const { Icon, text, label: fallback } = STATUS[status];
  return (
    <span className={cn("inline-flex items-center gap-1.5 whitespace-nowrap", className)}>
      <Icon aria-hidden className={cn("size-4 shrink-0", text)} strokeWidth={2.25} />
      <span>{label ?? fallback}</span>
    </span>
  );
}
