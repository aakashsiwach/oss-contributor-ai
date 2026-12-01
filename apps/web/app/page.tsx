import Link from "next/link";
import GitHubConnectionStatus from "./components/github-connection-status";
import DiscoveryDashboard from "./discovery-dashboard";

export default function Home() {
  return (
    <main className="shell">
      <header className="topbar">
        <Link className="brand" href="/">
          OSS Contributor AI
        </Link>
        <GitHubConnectionStatus />
      </header>
      <section className="hero">
        <p className="eyebrow">OPEN-SOURCE CONTRIBUTION WORKSPACE</p>
        <h1>Find meaningful work.<br /><span>Make it better.</span></h1>
        <p className="intro">Discover public GitHub projects and contribution opportunities. Review the context first; meaningful, maintainer-friendly contributions come before automation.</p>
        <div className="actions">
          <a className="primary" href="https://github.com/aakashsiwach/oss-contributor-ai" target="_blank" rel="noopener noreferrer">View project on GitHub</a>
          <a className="secondary" href="https://github.com/aakashsiwach/oss-contributor-ai/blob/main/docs/roadmap.md" target="_blank" rel="noopener noreferrer">View implementation roadmap</a>
        </div>
      </section>
      <DiscoveryDashboard />
      <section className="grid" aria-label="Platform workflow">
        <article><span>01</span><h2>Discover</h2><p>Find repositories and open issues that match your interests.</p></article>
        <article><span>02</span><h2>Understand</h2><p>Inspect project guidance, source code, and contribution context.</p></article>
        <article><span>03</span><h2>Improve</h2><p>Prepare focused changes, validate them, and review before contributing.</p></article>
      </section>
      <footer>Early development · Human approval before publishing contributions</footer>
    </main>
  );
}
