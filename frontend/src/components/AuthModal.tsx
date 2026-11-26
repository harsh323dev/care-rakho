"use client";

import { useState } from "react";
import { KeyRound, ShieldCheck } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import type { AppLanguage } from "@/lib/types";

interface AuthModalProps {
  open: boolean;
  defaultLanguage: AppLanguage;
  onClose: () => void;
  onAuthenticated: (token: string, user: { id: string; slug: string; display_name: string }) => Promise<void>;
}

export function AuthModal({
  open,
  defaultLanguage,
  onClose,
  onAuthenticated,
}: AuthModalProps) {
  const [mode, setMode] = useState<"register" | "login" | "forgot">("register");
  const [displayName, setDisplayName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [age, setAge] = useState("35");
  const [conditions, setConditions] = useState("");
  const [allergies, setAllergies] = useState("");
  const [emergencyContact, setEmergencyContact] = useState("");
  const [resetRequested, setResetRequested] = useState(false);
  const [resetCode, setResetCode] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [prototypeCode, setPrototypeCode] = useState<string | null>(null);
  const [infoMsg, setInfoMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  function switchMode(next: "register" | "login" | "forgot") {
    setMode(next);
    setError(null);
    setInfoMsg(null);
    if (next !== "forgot") {
      setResetRequested(false);
      setPrototypeCode(null);
    }
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setInfoMsg(null);
    setSubmitting(true);
    try {
      if (mode === "forgot") {
        if (!resetRequested) {
          const res = await fetch("/api/v1/auth/forgot-password", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ email: email.trim() }),
          });
          const data = await res.json().catch(() => ({}));
          if (!res.ok) {
            setError(data.detail || "Could not start password reset.");
            return;
          }
          setResetRequested(true);
          setPrototypeCode(data.prototype_reset_code || null);
          setInfoMsg(data.message || "Reset code generated.");
          return;
        }

        const res = await fetch("/api/v1/auth/reset-password", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            email: email.trim(),
            reset_code: resetCode.trim(),
            new_password: newPassword,
          }),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          setError(data.detail || "Could not reset password.");
          return;
        }
        setResetCode("");
        setNewPassword("");
        setResetRequested(false);
        setPrototypeCode(null);
        setMode("login");
        setInfoMsg("Password updated! Sign in with your email and new password.");
        return;
      }

      const endpoint = mode === "register" ? "/api/v1/auth/register" : "/api/v1/auth/login";
      const body =
        mode === "register"
          ? {
              display_name: displayName.trim(),
              email: email.trim(),
              password,
              age: parseInt(age, 10) || 35,
              preferred_language: defaultLanguage,
              conditions: conditions
                .split(",")
                .map((s) => s.trim())
                .filter(Boolean),
              allergies: allergies
                .split(",")
                .map((s) => s.trim())
                .filter(Boolean),
              emergency_contact: emergencyContact.trim() || "112",
            }
          : { email: email.trim(), password };

      const res = await fetch(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        setError(data.detail || "Authentication failed.");
        return;
      }
      await onAuthenticated(data.token, data.user);
      onClose();
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={(next) => !next && onClose()}>
      <DialogContent>
        <DialogHeader>
          <div className="flex items-center gap-2 text-teal-800">
            {mode === "forgot" ? (
              <KeyRound className="h-6 w-6 shrink-0" />
            ) : (
              <ShieldCheck className="h-6 w-6 shrink-0" />
            )}
            <DialogTitle>
              {mode === "register"
                ? "Create Your CareRakho Account"
                : mode === "login"
                  ? "Email Sign In"
                  : "Reset Password"}
            </DialogTitle>
          </div>
          <DialogDescription>
            Salted PBKDF2-SHA256 password hashing with open-source signed sessions (zero external lock-in).
          </DialogDescription>
        </DialogHeader>

        <div className="mt-4 inline-flex flex-wrap rounded-xl border border-slate-200 bg-slate-100 p-1 text-xs font-bold sm:text-sm">
          <button
            type="button"
            onClick={() => switchMode("register")}
            className={`rounded-lg px-3 py-1.5 ${
              mode === "register" ? "bg-white text-teal-800 shadow-sm" : "text-slate-600"
            }`}
          >
            Create Account
          </button>
          <button
            type="button"
            onClick={() => switchMode("login")}
            className={`rounded-lg px-3 py-1.5 ${
              mode === "login" ? "bg-white text-teal-800 shadow-sm" : "text-slate-600"
            }`}
          >
            Sign In
          </button>
          <button
            type="button"
            onClick={() => switchMode("forgot")}
            className={`rounded-lg px-3 py-1.5 ${
              mode === "forgot" ? "bg-white text-teal-800 shadow-sm" : "text-slate-600"
            }`}
          >
            Forgot Password
          </button>
        </div>

        <form onSubmit={handleSubmit} className="mt-4 space-y-3">
          {mode === "register" && (
            <div className="grid gap-3 sm:grid-cols-3">
              <label className="block sm:col-span-2">
                <span className="text-xs font-semibold text-slate-700">Full Name *</span>
                <Input
                  type="text"
                  required
                  value={displayName}
                  onChange={(e) => setDisplayName(e.target.value)}
                  placeholder="e.g. Harsh Agarwal"
                  className="mt-1"
                />
              </label>
              <label className="block">
                <span className="text-xs font-semibold text-slate-700">Age *</span>
                <Input
                  type="number"
                  min={1}
                  max={120}
                  required
                  value={age}
                  onChange={(e) => setAge(e.target.value)}
                  className="mt-1"
                />
              </label>
            </div>
          )}

          <div className={mode === "forgot" ? "space-y-3" : "grid gap-3 sm:grid-cols-2"}>
            <label className="block">
              <span className="text-xs font-semibold text-slate-700">Email Address *</span>
              <Input
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="you@example.com"
                className="mt-1"
              />
            </label>

            {mode !== "forgot" && (
              <label className="block">
                <span className="text-xs font-semibold text-slate-700">Password (min 6 chars) *</span>
                <Input
                  type="password"
                  required
                  minLength={6}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="Min 6 characters"
                  className="mt-1"
                />
              </label>
            )}
          </div>

          {mode === "forgot" && resetRequested && (
            <div className="grid gap-3 sm:grid-cols-2">
              <label className="block">
                <span className="text-xs font-semibold text-slate-700">6-Digit Reset Code *</span>
                <Input
                  type="text"
                  required
                  value={resetCode}
                  onChange={(e) => setResetCode(e.target.value)}
                  placeholder="e.g. 482910"
                  className="mt-1"
                />
              </label>
              <label className="block">
                <span className="text-xs font-semibold text-slate-700">New Password *</span>
                <Input
                  type="password"
                  required
                  minLength={6}
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  placeholder="Min 6 characters"
                  className="mt-1"
                />
              </label>
            </div>
          )}

          {mode === "register" && (
            <>
              <div className="grid gap-3 sm:grid-cols-2">
                <label className="block">
                  <span className="text-xs font-semibold text-slate-700">
                    Health Conditions (comma-separated)
                  </span>
                  <Input
                    type="text"
                    value={conditions}
                    onChange={(e) => setConditions(e.target.value)}
                    placeholder="e.g. Diabetes, Hypertension"
                    className="mt-1"
                  />
                </label>
                <label className="block">
                  <span className="text-xs font-semibold text-slate-700">
                    Allergies (comma-separated)
                  </span>
                  <Input
                    type="text"
                    value={allergies}
                    onChange={(e) => setAllergies(e.target.value)}
                    placeholder="e.g. Penicillin, Sulfa"
                    className="mt-1"
                  />
                </label>
              </div>
              <label className="block">
                <span className="text-xs font-semibold text-slate-700">Emergency Contact</span>
                <Input
                  type="text"
                  value={emergencyContact}
                  onChange={(e) => setEmergencyContact(e.target.value)}
                  placeholder="e.g. +91-98XXXXXX10 or 112"
                  className="mt-1"
                />
              </label>
            </>
          )}

          {infoMsg && (
            <div className="rounded-xl border border-teal-200 bg-teal-50 p-3 text-xs font-medium text-teal-950">
              <p>{infoMsg}</p>
              {prototypeCode && (
                <p className="mt-1 font-bold">
                  Prototype Reset Code: <span className="font-mono text-sm">{prototypeCode}</span>
                </p>
              )}
            </div>
          )}

          {error && <p className="text-sm font-semibold text-rose-700">{error}</p>}

          <div className="flex flex-col gap-2">
            <Button type="submit" size="lg" disabled={submitting} className="w-full">
              {submitting
                ? "Please wait..."
                : mode === "register"
                  ? "Create Account & Continue"
                  : mode === "login"
                    ? "Sign In with Email"
                    : resetRequested
                      ? "Verify Code & Reset Password"
                      : "Generate Reset Code"}
            </Button>

            {mode === "login" && (
              <button
                type="button"
                onClick={() => switchMode("forgot")}
                className="text-center text-xs font-semibold text-teal-700 hover:underline"
              >
                Forgot password? Reset with email code
              </button>
            )}
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
