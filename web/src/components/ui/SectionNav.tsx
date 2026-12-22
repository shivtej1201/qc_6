/* "On this page" for the long form screens (Settings, Connections) and the design system page: one button per section that
   scrolls to it and moves the keyboard focus to its heading. Buttons, not #links: the address is the app's route.
   Beside the form column above 1200 px (sticky), above it as a wrapped row below that. */
export function SectionNav({ sections }: { sections: [string, string][] }) {
  return (
    <nav className="form-toc" aria-label="On this page">
      <p className="section-label">On this page</p>
      <ul role="list">{sections.map(([id, label]) => (
        <li key={id}><button type="button" className="link-btn" onClick={() => jumpTo(id)}>{label}</button></li>))}</ul>
    </nav>
  );
}

export function jumpTo(id: string) {
  const el = document.getElementById(id);
  if (!el) return;
  el.scrollIntoView({ block: "start" });
  if (!el.hasAttribute("tabindex")) el.setAttribute("tabindex", "-1");
  el.focus({ preventScroll: true });
}
