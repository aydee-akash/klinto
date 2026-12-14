import type { Metadata } from "next";
import { Instrument_Sans, JetBrains_Mono, Newsreader } from "next/font/google";
import { LiveProvider } from "@/lib/live";
import "./globals.css";

// A tight editorial serif for headlines and the big numbers, as in the Melius reference.
const newsreader = Newsreader({ variable: "--font-newsreader", subsets: ["latin"], axes: ["opsz"], weight: "variable" });
// A plain, slightly narrow sans for everything you read or click.
const instrument = Instrument_Sans({ variable: "--font-instrument", subsets: ["latin"], weight: "variable" });
// Monospace only for data: SKUs, stores, times, run and PO numbers, shelf counts.
const jetbrains = JetBrains_Mono({ variable: "--font-jetbrains", subsets: ["latin"], weight: ["400", "500"] });

export const metadata: Metadata = {
  title: "Klinto",
  description: "Finds why a product ran out in a dark store, who is responsible, and fixes it.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className={`${newsreader.variable} ${instrument.variable} ${jetbrains.variable} h-full antialiased`}>
      <body className="min-h-full bg-paper">
        <a
          href="#main"
          className="sr-only focus:not-sr-only focus:absolute focus:left-3 focus:top-3 focus:z-50 focus:rounded-md focus:bg-card focus:px-3 focus:py-2"
        >
          Skip to content
        </a>
        <LiveProvider>
          <main id="main">{children}</main>
        </LiveProvider>
      </body>
    </html>
  );
}
