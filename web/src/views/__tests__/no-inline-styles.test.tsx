import { describe, expect, it } from "vitest";

/* UI-2: screens style themselves with classes (tokens + utilities), not inline style objects. The only inline styles
   allowed are computed geometry: a bar's width from data, a tooltip's position, an outline indent from a heading level.
   A new static `style={{ ... }}` in a screen fails here; move it to a class instead. */

const sources = import.meta.glob("../*.tsx", { query: "?raw", import: "default", eager: true }) as Record<string, string>;

/** Properties that may be set inline, and only from a computed value. */
const GEOMETRY = new Set(["width", "height", "left", "top", "paddingLeft", "flexGrow"]);
/** Named exceptions, each with its reason. */
const EXCEPTIONS: Record<string, string[]> = {
  "DesignSystem.tsx": ["background"],        // the design-system page paints each colour token as a swatch
};

type Use = { file: string; line: number; text: string; problem: string };

function inlineStyles(file: string, src: string): Use[] {
  const out: Use[] = [];
  const re = /style=\{/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(src))) {
    let depth = 1, i = m.index + m[0].length;           // the expression up to the matching brace
    while (i < src.length && depth) { if (src[i] === "{") depth++; else if (src[i] === "}") depth--; i++; }
    const expr = src.slice(m.index + m[0].length, i - 1).trim();
    const line = src.slice(0, m.index).split("\n").length;
    const where = { file, line, text: `style={${expr}}` };
    if (!expr.startsWith("{")) { out.push({ ...where, problem: "not an object literal" }); continue; }
    const body = expr.slice(1, -1);
    const props = [...body.matchAll(/(?:^|,)\s*([A-Za-z]+)\s*:/g)].map((p) => p[1]);
    const allowed = new Set([...GEOMETRY, ...(EXCEPTIONS[file] || [])]);
    const bad = props.filter((p) => !allowed.has(p));
    if (!props.length) out.push({ ...where, problem: "no properties found" });
    else if (bad.length) out.push({ ...where, problem: `not geometry: ${bad.join(", ")}` });
    else if (!/[`$(]|[A-Za-z_]\w*\s*[*/+-]|\b[a-z]\w*\(|:\s*[a-z_]\w*/.test(body)) out.push({ ...where, problem: "a fixed value: use a class" });
  }
  return out;
}

describe("inline styles in screens", () => {
  it("found the screen sources", () => {
    expect(Object.keys(sources).length).toBeGreaterThan(20);
  });
  it("are only computed geometry", () => {
    const found = Object.entries(sources).flatMap(([path, src]) => inlineStyles(path.replace("../", ""), src));
    expect(found).toEqual([]);
  });
  it("the check itself catches a fixed style and lets computed geometry through", () => {
    expect(inlineStyles("X.tsx", `<p style={{ marginTop: 10 }} />`)).toHaveLength(1);
    expect(inlineStyles("X.tsx", `<i style={{ width: 40 }} />`)).toHaveLength(1);
    expect(inlineStyles("X.tsx", `<i style={s} />`)).toHaveLength(1);
    expect(inlineStyles("X.tsx", "<i style={{ width: `${pct}%` }} />")).toEqual([]);
    expect(inlineStyles("X.tsx", `<i style={{ paddingLeft: (h.level - 1) * 12 }} />`)).toEqual([]);
    expect(inlineStyles("X.tsx", `<i style={{ flexGrow: mix[k] }} />`)).toEqual([]);
  });
});
