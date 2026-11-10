function App() {
  return (
    <main className="shell">
      <aside className="sidebar">
        <div className="brand"><span className="brand-mark">S</span><span>sentinel</span></div>
        <div className="workspace-label">WORKSPACE</div>
        <nav aria-label="Primary navigation">
          <a className="nav-link active" href="#overview">Overview</a>
          <a className="nav-link" href="#alerts">Alert queue</a>
          <a className="nav-link" href="#incidents">Incidents</a>
          <a className="nav-link" href="#events">Event explorer</a>
          <a className="nav-link" href="#sources">Sources</a>
        </nav>
        <div className="sidebar-footer"><span className="status-dot" /> Development environment</div>
      </aside>
      <section className="main-panel" id="overview">
        <header className="topbar"><span>Security operations</span><span className="env-pill">LOCAL PREVIEW</span></header>
        <div className="content">
          <div className="eyebrow">TUESDAY, NOVEMBER 10, 2026</div>
          <h1>Good morning.</h1>
          <p className="intro">Your security overview will appear here as the event pipeline and analyst workflows are implemented.</p>
          <div className="notice"><strong>Platform scaffold is running.</strong><span> This is a UI foundation, not live security telemetry yet.</span></div>
          <div className="metrics">
            <article className="metric"><span>Open incidents</span><strong>—</strong><small>Awaiting incident API</small></article>
            <article className="metric"><span>High-priority alerts</span><strong>—</strong><small>Awaiting detection pipeline</small></article>
            <article className="metric"><span>Events ingested</span><strong>—</strong><small>Awaiting ingestion service</small></article>
            <article className="metric"><span>Reporting sources</span><strong>—</strong><small>Awaiting source registry</small></article>
          </div>
          <section className="panel"><div className="panel-heading"><div><span className="eyebrow">NEXT DELIVERY</span><h2>Build the event pipeline</h2></div><span className="week-pill">WEEK 1</span></div><p>Establish tenant-aware database models, source identity, the event contract and the durable ingestion handoff.</p><div className="progress-track"><span /></div><small className="muted">Sprint 1 · 10–16 November</small></section>
          <footer>Sentinel · Security monitoring and incident investigation</footer>
        </div>
      </section>
    </main>
  )
}

export default App
