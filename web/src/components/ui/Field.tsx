import { type ReactElement, cloneElement, useId } from "react";

/* Form field (R1): a visible label, optional hint and error, wired to the control with id / aria-describedby /
   aria-invalid. Works with react-hook-form's register() spread on the child. */
export function Field({ label, hint, error, children }: { label: string; hint?: string; error?: string | null; children: ReactElement }) {
  const id = useId();
  const hintId = hint ? `${id}-h` : undefined, errId = error ? `${id}-e` : undefined;
  const described = [hintId, errId].filter(Boolean).join(" ") || undefined;
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      {cloneElement(children, { id, "aria-describedby": described, "aria-invalid": error ? true : undefined })}
      {hint && <p className="field-hint" id={hintId}>{hint}</p>}
      {error && <p className="field-error" id={errId} role="alert">{error}</p>}
    </div>
  );
}
