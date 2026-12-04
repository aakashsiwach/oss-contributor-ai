import type { Metadata } from "next";
import Link from "next/link";

export const metadata: Metadata = {
  title: "AI Open-Source Contribution Platform | OSS Contributor AI",
  description:
    "Find beginner-friendly GitHub issues, analyze repositories, build and validate focused fixes, and prepare human-reviewed open-source pull requests with AI assistance.",
  keywords: [
    "open source contributions",
    "GitHub issue discovery",
    "AI coding assistant",
    "open source contribution platform",
    "repository analysis",
    "AI pull request assistant",
  ],
  alternates: { canonical: "/" },
  openGraph: {
    title: "AI Open-Source Contribution Platform | OSS Contributor AI",
    description:
      "Discover beginner-friendly GitHub issues, understand repositories, validate focused changes, and prepare human-reviewed pull requests with AI assistance.",
    type: "website",
    url: "/",
    siteName: "OSS Contributor AI",
  },
  twitter: {
    card: "summary_large_image",
    title: "OSS Contributor AI",
    description: "Find GitHub issues, build focused fixes, and contribute to open source with AI assistance.",
  },
};

const features = [
  {
    number: "01",
    title: "Discover the right work",
    description:
      "Search GitHub repositories and open issues using languages, topics, labels, activity, and contribution-friendly filters.",
  },
  {
    number: "02",
    title: "Understand before changing",
    description:
      "Inspect repository guidance, project structure, dependencies, and security advisories at a pinned commit.",
  },
  {
    number: "03",
    title: "Build with guardrails",
    description:
      "Turn a well-scoped issue into a task, run work in an isolated environment, and validate the proposed changes.",
  },
  {
    number: "04",
    title: "Review every contribution",
    description:
      "Inspect the diff and validation evidence. GitHub writes happen only after explicit human approval.",
  },
];

const workflow = [
  "Connect your own GitHub account",
  "Discover repositories and actionable issues",
  "Inspect project context and plan a focused fix",
  "Run and validate the change in isolation",
  "Review the patch and approve a draft pull request",
];

export default function MarketingHome() {
  const structuredData = {
    "@context": "https://schema.org",
    "@graph": [
      {
        "@type": "WebSite",
        name: "OSS Contributor AI",
        url: "https://oss-contributor-ai.vercel.app/",
        description:
          "An AI-assisted workspace for discovering, understanding, validating, and contributing to open-source projects.",
      },
      {
        "@type": "SoftwareApplication",
        name: "OSS Contributor AI",
        applicationCategory: "DeveloperApplication",
        operatingSystem: "Web",
        url: "https://oss-contributor-ai.vercel.app/",
        description:
          "Find beginner-friendly GitHub issues, analyze repositories, build and validate focused fixes, and prepare human-reviewed open-source pull requests with AI assistance.",
        featureList: [
          "GitHub issue and repository discovery",
          "Repository context and codebase analysis",
          "AI-assisted contribution planning and implementation",
          "Isolated validation and human-reviewed pull requests",
          "Contribution workflow tracking",
        ],
      },
    ],
  };

  return (
    <main className="marketing-page">
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: JSON.stringify(structuredData) }}
      />
      <header className="marketing-nav shell">
        <Link className="brand marketing-brand" href="/">OSS Contributor AI</Link>
        <nav aria-label="Main navigation">
          <a href="#features">Features</a>
          <a href="#how-it-works">How it works</a>
          <a href="https://github.com/aakashsiwach/oss-contributor-ai" target="_blank" rel="noreferrer">GitHub</a>
        </nav>
        <Link className="auth-button marketing-login" href="/dashboard">Sign in</Link>
      </header>

      <section className="marketing-hero shell">
        <p className="eyebrow">A HUMAN-SUPERVISED OPEN-SOURCE WORKFLOW</p>
        <h1>Find meaningful work.<br /><span>Make open source better.</span></h1>
        <p className="marketing-lede">
          An AI-assisted workspace to discover contribution opportunities, understand unfamiliar
          codebases, validate focused fixes, and prepare pull requests maintainers can review.
        </p>
        <div className="actions">
          <Link className="primary" href="/dashboard">Get started with GitHub <span aria-hidden="true">→</span></Link>
          <a className="secondary" href="#how-it-works">Explore the workflow</a>
        </div>
        <p className="marketing-note">Your GitHub account. Your permissions. Your approval before publishing.</p>
        <div className="marketing-product-preview" aria-label="Product workflow preview">
          <div className="preview-topbar">
            <span className="preview-dots"><i /><i /><i /></span>
            <span>OSS Contributor AI / Workspace</span>
            <span className="preview-status">● Human approval enabled</span>
          </div>
          <div className="preview-body">
            <aside className="preview-sidebar">
              <strong>Workspace</strong>
              <span className="preview-active">⌕ &nbsp; Discover</span>
              <span>◫ &nbsp; Repositories</span>
              <span>☆ &nbsp; Saved opportunities</span>
              <span>⌘ &nbsp; Contexts</span>
              <span>▤ &nbsp; Tasks</span>
              <span>⑂ &nbsp; Pull requests</span>
            </aside>
            <div className="preview-main">
              <p className="eyebrow">CONTRIBUTION DISCOVERY</p>
              <h2>Find your next contribution</h2>
              <div className="preview-search">Search issues, repositories, languages, or topics… <b>Search GitHub</b></div>
              <div className="preview-result">
                <div><span className="preview-tag">GOOD FIRST ISSUE</span><span className="preview-muted"> · python / fastapi</span></div>
                <strong>Improve validation error details for nested request models</strong>
                <p>A focused issue with clear reproduction steps and a testable expected outcome.</p>
                <span className="preview-muted">Inspect context　 Save opportunity　 Qualify issue</span>
              </div>
              <div className="preview-result preview-result-muted">
                <span className="preview-tag">HELP WANTED</span>
                <strong>Document async client retry behaviour</strong>
                <p>Review repository instructions and existing tests before planning a change.</p>
              </div>
            </div>
          </div>
        </div>
      </section>

      <section id="features" className="marketing-section shell">
        <div className="marketing-section-heading">
          <p className="eyebrow">ONE WORKSPACE, FOUR STEPS</p>
          <h2>From finding an issue to a reviewable contribution</h2>
          <p>Keep discovery, repository intelligence, implementation, and review connected.</p>
        </div>
        <div className="marketing-feature-grid">
          {features.map((feature) => (
            <article className="marketing-feature" key={feature.number}>
              <span>{feature.number}</span>
              <h3>{feature.title}</h3>
              <p>{feature.description}</p>
            </article>
          ))}
        </div>
      </section>

      <section id="how-it-works" className="marketing-section marketing-workflow shell">
        <div className="marketing-section-heading">
          <p className="eyebrow">HOW IT WORKS</p>
          <h2>Automation with a human in control</h2>
          <p>Small, useful, evidence-backed changes — never mass-generated pull requests.</p>
        </div>
        <ol className="workflow-list">
          {workflow.map((step, index) => (
            <li key={step}><span>{String(index + 1).padStart(2, "0")}</span>{step}</li>
          ))}
        </ol>
      </section>

      <section className="marketing-cta shell">
        <p className="eyebrow">READY WHEN YOU ARE</p>
        <h2>Make your next open-source contribution count.</h2>
        <p>Connect GitHub to open your personal workspace. Repository access follows your GitHub permissions.</p>
        <Link className="primary" href="/dashboard">Open your workspace <span aria-hidden="true">→</span></Link>
      </section>

      <footer className="marketing-footer shell">
        <Link className="brand" href="/">OSS Contributor AI</Link>
        <span>Human-reviewed contributions. Respect for maintainers. Built for open source.</span>
        <span>© {new Date().getFullYear()} Aakash Siwach · MIT License</span>
        <span>Developed by <a href="https://github.com/aakashsiwach" target="_blank" rel="noreferrer">Aakash Siwach</a> · Powered by open-source technologies</span>
        <span className="marketing-footer-links">
          <a href="https://github.com/aakashsiwach" target="_blank" rel="noreferrer">GitHub profile ↗</a>
          <a href="https://www.linkedin.com/search/results/people/?keywords=Aakash%20Siwach" target="_blank" rel="noreferrer">LinkedIn ↗</a>
          <a href="https://github.com/aakashsiwach/oss-contributor-ai" target="_blank" rel="noreferrer">Source ↗</a>
        </span>
      </footer>
    </main>
  );
}
