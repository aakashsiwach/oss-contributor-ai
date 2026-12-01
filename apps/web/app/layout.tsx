import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "OSS Contributor AI",
  description: "Discover meaningful open-source contribution opportunities.",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
