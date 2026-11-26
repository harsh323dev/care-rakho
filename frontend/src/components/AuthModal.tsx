"use client";

import { useState } from "react";
import { ShieldCheck, X } from "lucide-react";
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
  const [mode, setMode] = useState<"register" | "login">("register");
  const [displayName, setDisplayName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [age, setAge] = useState("35");
  const [conditions, setConditions] = useState("");
  const [allergies, setAllergies] = useState("");
  const [emergencyContact, setEmergencyContact] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  if (!open) return null;

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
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
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 p-3 sm:p-4">
      <div className="max-h-[90dvh] w-full max-w-lg overflow-y-auto rounded-3xl border border-slate-200 bg-white p-5 shadow-2xl sm:p-6">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2 text-teal-800">
            <ShieldCheck className="h-6 w-6" />
            <h2 className="text-xl font-extrabold text-slate-900">
              {mode === "register" ? "Create Your CareRakho Account" : "Sign In to CareRakho"}
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-xl p-2 text-slate-500 hover:bg-slate-100"
            aria-label="Close"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <p className="mt-1 text-xs text-slate-600">
          Open-source local session auth (zero third-party lock-in). Your personal health profile
          stays private to your account.
        </p>

        <div className="mt-4 inline-flex rounded-xl border border-slate-200 bg-slate-100 p-1 text-sm font-bold">
          <button
            type="button"
            onClick={() => {
              setMode("register");
              setError(null);
            }}
            className={`rounded-lg px-4 py-1.5 ${
              mode === "register" ? "bg-white text-teal-800 shadow-sm" : "text-slate-600"
            }`}
          >
            Create Account
          </button>
          <button
            type="button"
            onClick={() => {
              setMode("login");
              setError(null);
            }}
            className={`rounded-lg px-4 py-1.5 ${
              mode === "login" ? "bg-white text-teal-800 shadow-sm" : "text-slate-600"
            }`}
          >
            Sign In
          </button>
        </div>

        <form onSubmit={handleSubmit} className="mt-4 space-y-3">
          {mode === "register" && (
            <div className="grid gap-3 sm:grid-cols-3">
              <label className="block sm:col-span-2">
                <span className="text-xs font-semibold text-slate-700">Full Name *</span>
                <input
                  type="text"
                  required
                  value={displayName}
                  onChange={(e) => setDisplayName(e.target.value)}
                  placeholder="e.g. Harsh Agarwal"
                  className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-sm"
                />
              </label>
              <label className="block">
                <span className="text-xs font-semibold text-slate-700">Age *</span>
                <input
                  type="number"
                  min={1}
                  max={120}
                  required
                  value={age}
                  onChange={(e) => setAge(e.target.value)}
                  className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-sm"
                />
              </label>
            </div>
          )}

          <div className="grid gap-3 sm:grid-cols-2">
            <label className="block">
              <span className="text-xs font-semibold text-slate-700">Email *</span>
              <input
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="you@example.com"
                className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-sm"
              />
            </label>
            <label className="block">
              <span className="text-xs font-semibold text-slate-700">Password / PIN *</span>
              <input
                type="password"
                required
                minLength={4}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="Min 4 chars"
                className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-sm"
              />
            </label>
          </div>

          {mode === "register" && (
            <>
              <div className="grid gap-3 sm:grid-cols-2">
                <label className="block">
                  <span className="text-xs font-semibold text-slate-700">
                    Health Conditions (comma-separated)
                  </span>
                  <input
                    type="text"
                    value={conditions}
                    onChange={(e) => setConditions(e.target.value)}
                    placeholder="e.g. Diabetes, Hypertension"
                    className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-sm"
                  />
                </label>
                <label className="block">
                  <span className="text-xs font-semibold text-slate-700">
                    Allergies (comma-separated)
                  </span>
                  <input
                    type="text"
                    value={allergies}
                    onChange={(e) => setAllergies(e.target.value)}
                    placeholder="e.g. Penicillin, Sulfa"
                    className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-sm"
                  />
                </label>
              </div>
              <label className="block">
                <span className="text-xs font-semibold text-slate-700">Emergency Contact</span>
                <input
                  type="text"
                  value={emergencyContact}
                  onChange={(e) => setEmergencyContact(e.target.value)}
                  placeholder="e.g. +91-98XXXXXX10 or 112"
                  className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-sm"
                />
              </label>
            </>
          )}

          {error && <p className="text-sm font-semibold text-rose-700">{error}</p>}

          <button
            type="submit"
            disabled={submitting}
            className="min-h-[46px] w-full rounded-2xl bg-teal-700 font-bold text-white hover:bg-teal-800 disabled:opacity-50"
          >
            {submitting
              ? "Please wait..."
              : mode === "register"
                ? "Create Account & Open My Dashboard"
                : "Sign In"}
          </button>
        </form>
      </div>
    </div>
  );
}
