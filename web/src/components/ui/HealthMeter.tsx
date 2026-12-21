import { cn } from "../../lib/utils";

/* A 0–100 health score as a number with a thin bar (UI-2). The number is the content; the bar is decoration.
   No bands or colours are added on top of the score: they would be a judgement the scoring formula doesn't make.
   A missing score is a dash with the reason, never 0. */
export function HealthMeter({ score, missing = "No completed check yet", className }: { score: number | null | undefined; missing?: string; className?: string }) {
  if (score == null) return <span className="faint" title={missing}>–<span className="sr-only"> {missing}</span></span>;
  const v = Math.max(0, Math.min(100, score));
  return (
    <span className={cn("meter", className)}>
      <b className="num">{Math.round(score)}</b>
      <span className="meter-bar" aria-hidden="true"><i style={{ width: `${v}%` }} /></span>
    </span>
  );
}
