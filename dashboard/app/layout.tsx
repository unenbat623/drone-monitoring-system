import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: process.env.NEXT_PUBLIC_SIMULATION_SNAPSHOT === "1" ? "Observation Monitor (simulation)" : "Observation Monitor",
  description: "Passive observation monitoring dashboard",
};

export default function Layout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="en"><body>{children}</body></html>;
}
