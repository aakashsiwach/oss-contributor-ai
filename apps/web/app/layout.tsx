import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  metadataBase: new URL("https://oss-contributor-ai.vercel.app"),
  title: {
    default: "AI Open-Source Contribution Platform | OSS Contributor AI",
    template: "%s | OSS Contributor AI",
  },
  description:
    "Find beginner-friendly GitHub issues, analyze repositories, build and validate focused fixes, and prepare human-reviewed open-source pull requests with AI assistance.",
  applicationName: "OSS Contributor AI",
  category: "developer tools",
  keywords: [
    "AI open-source contribution platform",
    "GitHub issue discovery",
    "good first issue finder",
    "open-source contribution assistant",
    "AI repository analysis",
    "GitHub pull request assistant",
  ],
  icons: {
    icon: [{ url: "/icon.svg", type: "image/svg+xml" }],
    shortcut: ["/icon.svg"],
    apple: [{ url: "/icon.svg", type: "image/svg+xml" }],
  },
  robots: { index: true, follow: true },
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
