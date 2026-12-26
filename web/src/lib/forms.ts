// Form rules (Zod) shared by the forms that run on React Hook Form. The server checks the same
// things again; these give the answer before a round trip, in the same words.
import { z } from "zod";

const email = z.string().trim().email("That doesn't look like an e-mail address.");

export const signInSchema = z.object({
  email,
  password: z.string().min(1, "Type your password."),
});
export const codeSchema = z.object({
  code: z.string().trim().min(6, "Type the 6-digit code, or a recovery code."),
});
export const passwordChangeSchema = z.object({
  current: z.string().min(1, "Type your current password."),
  next: z.string().min(10, "The new password needs at least 10 characters."),
});
export const twoFactorCodeSchema = z.object({
  code: z.string().transform((s) => s.replace(/\D/g, "")).pipe(z.string().length(6, "The code has 6 digits.")),
});
export const passwordOnlySchema = z.object({ password: z.string().min(1, "Type your password.") });
export const resetSchema = z.object({ password: z.string().min(10, "The new password needs at least 10 characters.") });

/** Sign-up: a work address from one of the allowed domains, and the password typed twice. */
export const signUpSchema = (domains: string[]) => z.object({
  email: email.refine((v) => domains.includes(v.toLowerCase().split("@").pop() || ""),
    { message: `Use your work e-mail (${domains.map((d) => "@" + d).join(", ")}).` }),
  password: z.string().min(10, "The password needs at least 10 characters."),
  again: z.string(),
}).refine((v) => v.password === v.again, { message: "The two passwords don't match.", path: ["again"] });

/** Splits "a@x.com, b@y.com; c@z.com" into addresses. */
export const splitAddresses = (s: string) => s.split(/[,;\s]+/).map((x) => x.trim()).filter(Boolean);

export const mailSchema = z.object({
  enabled: z.boolean(),
  host: z.string().trim(),
  security: z.enum(["starttls", "ssl", "none"]),
  port: z.coerce.number().int("The port is a whole number.").min(1, "The port is 1 to 65535.").max(65535, "The port is 1 to 65535."),
  username: z.string(),
  password: z.string(),
  clearPassword: z.boolean(),
  sender: z.string().trim().refine((s) => !s || email.safeParse(s).success, "The sender isn't a valid e-mail address."),
  recipients: z.string().superRefine((s, ctx) => {
    const list = splitAddresses(s);
    if (list.length > 20) ctx.addIssue({ code: z.ZodIssueCode.custom, message: "Up to 20 recipients." });
    const bad = list.filter((a) => !email.safeParse(a).success);
    if (bad.length) ctx.addIssue({ code: z.ZodIssueCode.custom, message: `Not an e-mail address: ${bad.slice(0, 3).join(", ")}` });
  }),
  attach_report: z.boolean(),
}).superRefine((v, ctx) => {
  if (!v.enabled) return;
  if (!v.host) ctx.addIssue({ code: z.ZodIssueCode.custom, path: ["host"], message: "Sending is on, so the SMTP host is needed." });
  if (!v.sender) ctx.addIssue({ code: z.ZodIssueCode.custom, path: ["sender"], message: "Sending is on, so a sender e-mail is needed." });
  if (!splitAddresses(v.recipients).length) ctx.addIssue({ code: z.ZodIssueCode.custom, path: ["recipients"], message: "Sending is on, so at least one recipient is needed." });
});
export type MailValues = z.infer<typeof mailSchema>;
/** What the form holds before parsing (the port is typed as text and coerced). */
export type MailInput = z.input<typeof mailSchema>;

/** The first message among a form's errors, for one error line under the form. */
export function firstError(errors: Record<string, { message?: unknown } | undefined>): string | null {
  for (const e of Object.values(errors)) if (e && typeof e.message === "string") return e.message;
  return null;
}

/** Every message among a form's errors, in field order, for a form that lists all its problems at once. */
export function allErrors(errors: Record<string, { message?: unknown } | undefined>): string[] {
  return Object.values(errors).flatMap((e) => (e && typeof e.message === "string" ? [e.message] : []));
}
