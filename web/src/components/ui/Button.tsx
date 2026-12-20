import { forwardRef, type ButtonHTMLAttributes, type ReactNode } from "react";
import { cn } from "../../lib/utils";

/* One button for the whole app (R1). It renders the existing .btn classes, so screens that still write
   <button className="btn"> by hand look the same. `busy` keeps the button's size, disables it and tells
   screen readers it's working; the label changes only if `busyText` is given. */
export type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "default" | "primary" | "quiet" | "danger";
  size?: "small" | "normal" | "big";
  busy?: boolean;
  busyText?: string;
  icon?: ReactNode;
};

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { variant = "default", size = "normal", busy = false, busyText, icon, className, children, disabled, type = "button", ...rest }, ref) {
  return (
    <button ref={ref} type={type} {...rest} disabled={disabled || busy} aria-busy={busy || undefined}
      className={cn("btn", variant !== "default" && variant, size !== "normal" && size, className)}>
      {busy ? <span className="spinner sm" aria-hidden="true" /> : icon}
      {busy && busyText ? busyText : children}
    </button>
  );
});
