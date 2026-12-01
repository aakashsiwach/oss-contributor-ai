import WorkspaceShell from "./components/workspace-shell";

export default function Home() {
  return (
    <main className="shell">
      <WorkspaceShell />
      <section className="grid" aria-label="Platform workflow">
        <article><span>01</span><h2>Discover</h2><p>Find repositories and open issues that match your interests.</p></article>
        <article><span>02</span><h2>Understand</h2><p>Inspect project guidance, source code, and contribution context.</p></article>
        <article><span>03</span><h2>Improve</h2><p>Prepare focused changes, validate them, and review before contributing.</p></article>
      </section>
      <footer>Early development · Human approval before publishing contributions</footer>
    </main>
  );
}
