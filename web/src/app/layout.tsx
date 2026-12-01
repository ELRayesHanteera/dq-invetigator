import { Suspense } from "react";
import type { Metadata } from "next";
import { Inter, JetBrains_Mono } from "next/font/google";
import "./globals.css";
import { SidebarNav } from "@/components/sidebar-nav";

const inter = Inter({
  variable: "--font-inter",
  subsets: ["latin"],
  display: "swap",
});

const jetbrainsMono = JetBrains_Mono({
  variable: "--font-jetbrains-mono",
  subsets: ["latin"],
  display: "swap",
});

export const metadata: Metadata = {
  title: "DQ Investigator — Reliability Command Center",
  description:
    "Evidence-verified AI Incident Investigator & Data Reliability Command Center for SQL Server, Oracle, and Apache Doris pipelines.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className={`${inter.variable} ${jetbrainsMono.variable} dark`}>
      <body className="min-h-screen bg-[#090D16] text-slate-100 antialiased selection:bg-cyan-500/30 selection:text-cyan-100">
        <div className="flex min-h-screen">
          <Suspense
            fallback={
              <aside className="fixed inset-y-0 left-0 z-30 w-60 border-r border-[#1E293B] bg-[#0B101B]/95" />
            }
          >
            <SidebarNav />
          </Suspense>
          <main className="ml-60 flex-1 min-w-0">
            <div className="mx-auto max-w-[1600px] px-6 py-6 lg:px-8">{children}</div>
          </main>
        </div>
      </body>
    </html>
  );
}
