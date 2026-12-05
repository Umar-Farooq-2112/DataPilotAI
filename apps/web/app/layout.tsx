import type { Metadata } from "next";
import { IBM_Plex_Sans, JetBrains_Mono } from "next/font/google";

import { Providers } from "@/src/components/providers";

import "./globals.css";

// SPEC-016 R10 font pairing ("Developer Mono", ui-ux-pro-max typography data): IBM Plex Sans for
// UI text, JetBrains Mono for code/data — a professional developer-tool pairing. CSS variable
// names are kept as `--font-geist-*` so globals.css and every consumer need no further changes.
const geistSans = IBM_Plex_Sans({
  variable: "--font-geist-sans",
  subsets: ["latin"],
  weight: ["400", "500", "600", "700"],
});

const geistMono = JetBrains_Mono({
  variable: "--font-geist-mono",
  subsets: ["latin"],
});

export const metadata: Metadata = {
  title: "Datapilot AI",
  description: "The safe agent layer between AI and your SQL database.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html
      lang="en"
      className={`${geistSans.variable} ${geistMono.variable} h-full antialiased`}
    >
      <body className="min-h-full flex flex-col">
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
