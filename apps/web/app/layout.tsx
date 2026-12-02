import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  metadataBase: new URL("https://oss-contributor-ai.vercel.app"),
  title: {
    default: "OSS Contributor AI — Find meaningful open-source work",
    template: "%s | OSS Contributor AI",
  },
  description:
    "Discover actionable open-source issues, understand repositories, validate focused fixes, and prepare maintainer-friendly pull requests with AI assistance.",
  applicationName: "OSS Contributor AI",
  category: "developer tools",
  robots: { index: true, follow: true },
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
