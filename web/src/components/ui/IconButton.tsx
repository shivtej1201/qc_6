import { forwardRef, type ButtonHTMLAttributes, type ReactNode } from "react";
import { cn } from "../../lib/utils";

/* An icon-only button (UI-1). `label` is required: it is the accessible name and the tooltip shown on hover and on
   keyboard focus (CSS, .tip), so the meaning is never only in the picture. */
export const IconButton = forwardRef<HTMLButtonElement, ButtonHTMLAttributes<HTMLButtonElement> & { label: string; icon: ReactNode; tipSide?: "right" | "bottom" }>(
  function IconButton({ label, icon, tipSide = "bottom", className, type = "button", ...rest }, ref) {
    return (
      <button ref={ref} type={type} aria-label={label} data-tip={label} {...rest} className={cn("icon-btn tip", `tip-${tipSide}`, className)}>
        {icon}
      </button>
    );
  });
