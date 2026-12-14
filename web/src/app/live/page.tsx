import { Suspense } from "react";
import { Console } from "@/components/console";

export default function LivePage() {
  return (
    <Suspense fallback={<div className="min-h-dvh bg-paper" />}>
      <Console />
    </Suspense>
  );
}
