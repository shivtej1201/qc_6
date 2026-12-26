// Form rules: the messages users see, and what React Hook Form gets from the resolver. Written before the Zod 4
// upgrade and run unchanged on both versions.
import { describe, expect, it } from "vitest";
import { zodResolver } from "@hookform/resolvers/zod";
import {
  codeSchema, mailSchema, passwordChangeSchema, resetSchema, signInSchema, signUpSchema, splitAddresses, twoFactorCodeSchema,
} from "../lib/forms";

const msgs = (r: { success: boolean; error?: { issues: { message: string; path: PropertyKey[] }[] } }) =>
  r.success ? [] : r.error!.issues.map((i) => `${i.path.join(".")}: ${i.message}`);

const MAIL = { enabled: true, host: "smtp.example.test", security: "starttls" as const, port: "587", username: "", password: "",
  clearPassword: false, sender: "qc@example.test", recipients: "a@example.test, b@example.test", attach_report: false };

describe("form rules", () => {
  it("sign in: e-mail trimmed and checked, password required", () => {
    expect(signInSchema.safeParse({ email: "  me@example.test ", password: "x" })).toMatchObject({ success: true, data: { email: "me@example.test" } });
    expect(msgs(signInSchema.safeParse({ email: "nope", password: "" }))).toEqual([
      "email: That doesn't look like an e-mail address.", "password: Type your password."]);
  });

  it("codes and passwords", () => {
    expect(msgs(codeSchema.safeParse({ code: " 123 " }))).toEqual(["code: Type the 6-digit code, or a recovery code."]);
    expect(twoFactorCodeSchema.safeParse({ code: "12 34-56" })).toMatchObject({ success: true, data: { code: "123456" } });
    expect(msgs(twoFactorCodeSchema.safeParse({ code: "12345" }))).toEqual(["code: The code has 6 digits."]);
    expect(msgs(passwordChangeSchema.safeParse({ current: "", next: "short" }))).toEqual([
      "current: Type your current password.", "next: The new password needs at least 10 characters."]);
    expect(resetSchema.safeParse({ password: "0123456789" }).success).toBe(true);
  });

  it("sign up: allowed domains and matching passwords", () => {
    const s = signUpSchema(["example.test"]);
    expect(s.safeParse({ email: "a@Example.test", password: "0123456789", again: "0123456789" }).success).toBe(true);
    expect(msgs(s.safeParse({ email: "a@other.test", password: "0123456789", again: "0123456789" }))).toEqual([
      "email: Use your work e-mail (@example.test)."]);
    expect(msgs(s.safeParse({ email: "a@other.test", password: "0123456789", again: "x" }))).toEqual([   // both shown
      "email: Use your work e-mail (@example.test).", "again: The two passwords don't match."]);
    expect(msgs(s.safeParse({ email: "a@example.test", password: "0123456789", again: "x" }))).toEqual([
      "again: The two passwords don't match."]);
  });

  it("mail settings: port coerced, recipients split and checked, required fields when sending is on", () => {
    expect(mailSchema.safeParse(MAIL)).toMatchObject({ success: true, data: { port: 587 } });
    expect(splitAddresses("a@x.test, b@y.test; c@z.test")).toEqual(["a@x.test", "b@y.test", "c@z.test"]);
    expect(msgs(mailSchema.safeParse({ ...MAIL, port: "70000" }))).toEqual(["port: The port is 1 to 65535."]);
    expect(msgs(mailSchema.safeParse({ ...MAIL, port: "1.5" }))).toEqual(["port: The port is a whole number."]);
    expect(msgs(mailSchema.safeParse({ ...MAIL, sender: "bad" }))).toEqual(["sender: The sender isn't a valid e-mail address."]);
    expect(msgs(mailSchema.safeParse({ ...MAIL, recipients: "a@example.test, nope" }))).toEqual(["recipients: Not an e-mail address: nope"]);
    const many = Array.from({ length: 21 }, (_, i) => `u${i}@example.test`).join(",");
    expect(msgs(mailSchema.safeParse({ ...MAIL, recipients: many }))).toEqual(["recipients: Up to 20 recipients."]);
    expect(msgs(mailSchema.safeParse({ ...MAIL, host: "", sender: "", recipients: "" }))).toEqual([
      "host: Sending is on, so the SMTP host is needed.", "sender: Sending is on, so a sender e-mail is needed.",
      "recipients: Sending is on, so at least one recipient is needed."]);
    expect(mailSchema.safeParse({ ...MAIL, enabled: false, host: "", sender: "", recipients: "" }).success).toBe(true);
  });

  it("resolver: React Hook Form gets parsed values or field errors with the same messages", async () => {
    const opts = { fields: {}, shouldUseNativeValidation: false } as never;
    const ok = await zodResolver(signInSchema)({ email: " me@example.test", password: "x" }, undefined, opts);
    expect(ok).toEqual({ values: { email: "me@example.test", password: "x" }, errors: {} });
    const bad = await zodResolver(signInSchema)({ email: "nope", password: "" }, undefined, opts);
    expect(bad.values).toEqual({});
    expect((bad.errors as Record<string, { message: string }>).email.message).toBe("That doesn't look like an e-mail address.");
    expect((bad.errors as Record<string, { message: string }>).password.message).toBe("Type your password.");
  });
});
