import type { Metadata } from "next";
import WorkspaceShell from "../components/workspace-shell";

export const metadata: Metadata = {
  title: "Dashboard",
  description: "Your private OSS Contributor AI workspace.",
  robots: { index: false, follow: false },
};

export default function DashboardPage() {
  return (
    <main className="shell dashboard-page">
      <WorkspaceShell />
    </main>
  );
}
