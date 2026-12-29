import type { Metadata, Viewport } from "next";
import "./globals.css";

// Only the public simulation can be installed: the private Python dashboard serves none of these files.
const simulation = process.env.NEXT_PUBLIC_SIMULATION_SNAPSHOT === "1";

export const viewport: Viewport = { themeColor: "#0E1020" };

export const metadata: Metadata = {
  title: simulation ? "Observation Monitor (simulation)" : "Observation Monitor",
  ...(simulation && {
    manifest: "/manifest.json",
    icons: { icon: "/icon.svg", apple: "/apple-touch-icon.png" },
    appleWebApp: { capable: true, title: "Observation" },
  }),
  description: "Passive observation monitoring dashboard",
};

export default function Layout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="en"><body>{children}{simulation && <script src="/pwa.js" defer />}</body></html>;
}
