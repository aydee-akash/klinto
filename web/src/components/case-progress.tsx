"use client";

// A case's progress as a vertical timeline, steps alternating left and right, after the
// origin-ui comp-537 reference (shadcn timeline in components/ui/timeline.tsx). Done steps are ink,
// steps still to come are faint and say "Not yet", so the state never rests on shade alone.

import { Timeline, TimelineDate, TimelineHeader, TimelineIndicator, TimelineItem, TimelineSeparator } from "@/components/ui/timeline";
import { type CaseDetail, dayTime } from "@/lib/api";

// Mirror every other step onto the left half (the reference's classes, unchanged).
const ALTERNATE =
  "w-[calc(50%-1.5rem)] odd:ms-auto even:text-right even:group-data-[orientation=vertical]/timeline:ms-0 even:group-data-[orientation=vertical]/timeline:me-8 even:group-data-[orientation=vertical]/timeline:[&_[data-slot=timeline-indicator]]:-right-6 even:group-data-[orientation=vertical]/timeline:[&_[data-slot=timeline-indicator]]:left-auto even:group-data-[orientation=vertical]/timeline:[&_[data-slot=timeline-indicator]]:translate-x-1/2 even:group-data-[orientation=vertical]/timeline:[&_[data-slot=timeline-separator]]:-right-6 even:group-data-[orientation=vertical]/timeline:[&_[data-slot=timeline-separator]]:left-auto even:group-data-[orientation=vertical]/timeline:[&_[data-slot=timeline-separator]]:translate-x-1/2";

/** When each step first happened, from the case's own log. */
function steps(c: CaseDetail) {
  const first = (...actions: string[]) => c.audit.find((e) => actions.includes(e.action))?.sim_ts ?? null;
  return [
    { title: "Opened", at: c.opened_at },
    { title: "Cause found", at: first("cause_found") },
    { title: "Fix proposed", at: first("action_proposed") },
    { title: "Fix under way", at: first("action_approved", "action_executed") },
    { title: "Recovered", at: c.status === "recovered" || c.status === "closed" ? c.recovered_at : null },
  ];
}

export function CaseProgress({ c }: { c: CaseDetail }) {
  const list = steps(c);
  const reached = list.reduce((n, s, i) => (s.at ? i + 1 : n), 0);
  return (
    <section aria-labelledby="progress" className="mt-6">
      <h3 id="progress" className="text-[15px] font-semibold">
        Progress
      </h3>
      <Timeline value={reached} className="mt-4">
        {list.map((s, i) => {
          const done = i < reached;
          return (
            <TimelineItem
              key={s.title}
              step={i + 1}
              className={`${ALTERNATE} group-data-[orientation=vertical]/timeline:not-last:pb-8`}
            >
              <TimelineHeader>
                <TimelineSeparator className="bg-ink/10" />
                <TimelineDate className="font-mono text-[12px] font-normal">
                  {s.at ? dayTime(s.at) : "Not yet"}
                </TimelineDate>
                <p className={`text-[15px] font-medium ${done ? "text-ink" : "text-muted-foreground"}`}>
                  {s.title}
                  <span className="sr-only">{done ? ", done" : ", not yet"}</span>
                </p>
                <TimelineIndicator className="border-ink/20 bg-white group-data-completed/timeline-item:border-ink" />
              </TimelineHeader>
            </TimelineItem>
          );
        })}
      </Timeline>
    </section>
  );
}
