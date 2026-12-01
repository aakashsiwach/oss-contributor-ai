export default function Home() {
  return (
    <main className="shell">
      <header className="topbar">
        <a className="brand" href="/">OSS Contributor AI</a>
        <span className="status"><span className="dot" /> Foundation preview</span>
      </header>
      <section className="hero">
        <p className="eyebrow">OPEN-SOURCE CONTRIBUTION WORKSPACE</p>
        <h1>Find meaningful work.<br /><span>Make it better.</span></h1>
        <p className="intro">Discover public GitHub projects, investigate contribution opportunities, and prepare thoughtful, well-tested improvements with AI assistance.</p>
        <div className="actions">
          <a className="primary" href="https://github.com/aakashsiwach/oss-contributor-ai">View project on GitHub</a>
          <a className="secondary" href="https://github.com/aakashsiwach/oss-contributor-ai/blob/main/docs/roadmap.md">View implementation roadmap</a>
        </div>
      </section>
      <section className="grid" aria-label="Platform workflow">
        <article><span>01</span><h2>Discover</h2><p>Find repositories and open issues that match your interests.</p></article>
        <article><span>02</span><h2>Understand</h2><p>Inspect project guidance, source code, and contribution context.</p></article>
        <article><span>03</span><h2>Improve</h2><p>Prepare focused changes, validate them, and review before contributing.</p></article>
      </section>
      <footer>Early development · Human approval before publishing contributions</footer>
    </main>
  );
}
