"use client";

import { useState } from "react";
import { KeyRound, MessageSquare, ShieldCheck, Sparkles } from "lucide-react";
import { Modal } from "@/components/Modal";
import type { AppLanguage } from "@/lib/types";

interface AuthModalProps {
  open: boolean;
  defaultLanguage: AppLanguage;
  onClose: () => void;
  onAuthenticated: (
    token: string,
    user: { id: string; slug: string; display_name: string }
  ) => Promise<void>;
}

export function AuthModal({
  open,
  defaultLanguage,
  onClose,
  onAuthenticated,
}: AuthModalProps) {
  const [mode, setMode] = useState<"pin" | "register" | "login" | "forgot">("pin");
  const [displayName, setDisplayName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [age, setAge] = useState("35");
  const [conditions, setConditions] = useState("");
  const [allergies, setAllergies] = useState("");
  const [emergencyContact, setEmergencyContact] = useState("");

  // WhatsApp / Telegram PIN mode state
  const [pinChannel, setPinChannel] = useState<"whatsapp" | "telegram">("whatsapp");
  const [pinHandle, setPinHandle] = useState("+91-9876543210");
  const [pinCode, setPinCode] = useState("");

  // Forgot password state
  const [resetRequested, setResetRequested] = useState(false);
  const [resetCode, setResetCode] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [prototypeCode, setPrototypeCode] = useState<string | null>(null);

  const [infoMsg, setInfoMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  function switchMode(next: "pin" | "register" | "login" | "forgot") {
    setMode(next);
    setError(null);
    setInfoMsg(null);
    if (next !== "forgot") {
      setResetRequested(false);
      setPrototypeCode(null);
    }
  }

  async function handleRequestPin() {
    const handle = pinHandle.trim();
    if (!handle) {
      setError("Please enter your phone number or Telegram ID.");
      return;
    }
    setError(null);
    setInfoMsg(null);
    setSubmitting(true);
    try {
      const res = await fetch("/api/v1/auth/channel-pin/request", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ channel: pinChannel, sender_handle: handle }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        setError(data.detail || "Could not generate PIN.");
        return;
      }
      if (data.pin) {
        setPinCode(data.pin);
      }
      setInfoMsg(
        `Generated 6-digit PIN: 🔑 ${data.pin} (Auto-filled below). In live production, this is sent over ${pinChannel}. Click "Sign In with PIN" to log in!`
      );
    } finally {
      setSubmitting(false);
    }
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setInfoMsg(null);
    setSubmitting(true);
    try {
      if (mode === "pin") {
        const handle = pinHandle.trim();
        const pin = pinCode.trim();
        if (!handle || !pin) {
          setError("Please enter both your handle and the 6-digit PIN.");
          return;
        }
        const res = await fetch("/api/v1/auth/channel-pin/login", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ channel: pinChannel, sender_handle: handle, pin }),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          setError(data.detail || "Invalid or expired PIN. Please try again.");
          return;
        }
        await onAuthenticated(data.token, data.user);
        onClose();
        return;
      }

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

  const inputCls =
    "mt-1 flex min-h-[44px] w-full min-w-0 rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-teal-600 focus:outline-none focus:ring-2 focus:ring-teal-600/20 disabled:cursor-not-allowed disabled:opacity-50";

  return (
    <Modal open={open} onClose={onClose} className="max-w-md sm:max-w-lg">
      <div className="flex flex-col space-y-1.5 pr-8">
        <div className="flex items-center gap-2.5 text-teal-800">
          {mode === "pin" ? (
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-teal-100 text-teal-800">
              <MessageSquare className="h-5 w-5" />
            </div>
          ) : mode === "forgot" ? (
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-amber-100 text-amber-800">
              <KeyRound className="h-5 w-5" />
            </div>
          ) : (
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-emerald-100 text-emerald-800">
              <ShieldCheck className="h-5 w-5" />
            </div>
          )}
          <div>
            <h2 className="text-xl font-extrabold tracking-tight text-slate-900">
              {mode === "pin"
                ? "WhatsApp / Telegram Fast Login"
                : mode === "register"
                  ? "Create CareRakho Account"
                  : mode === "login"
                    ? "Email & Password Sign In"
                    : "Reset Password"}
            </h2>
            <p className="text-xs text-slate-500">
              {mode === "pin"
                ? "Instant passwordless login for elders & caregivers using a 6-digit code."
                : "Open-source zero-key authentication with salted PBKDF2-SHA256."}
            </p>
          </div>
        </div>
      </div>

      {/* Auth Tabs */}
      <div className="mt-3 grid grid-cols-4 rounded-xl border border-slate-200 bg-slate-100 p-1 text-xs font-bold">
        <button
          type="button"
          onClick={() => switchMode("pin")}
          className={`rounded-lg py-1.5 transition ${
            mode === "pin"
              ? "bg-white text-teal-800 shadow-sm"
              : "text-slate-600 hover:text-slate-900"
          }`}
        >
          Chat PIN ⚡
        </button>
        <button
          type="button"
          onClick={() => switchMode("login")}
          className={`rounded-lg py-1.5 transition ${
            mode === "login"
              ? "bg-white text-teal-800 shadow-sm"
              : "text-slate-600 hover:text-slate-900"
          }`}
        >
          Sign In
        </button>
        <button
          type="button"
          onClick={() => switchMode("register")}
          className={`rounded-lg py-1.5 transition ${
            mode === "register"
              ? "bg-white text-teal-800 shadow-sm"
              : "text-slate-600 hover:text-slate-900"
          }`}
        >
          Sign Up
        </button>
        <button
          type="button"
          onClick={() => switchMode("forgot")}
          className={`rounded-lg py-1.5 transition ${
            mode === "forgot"
              ? "bg-white text-teal-800 shadow-sm"
              : "text-slate-600 hover:text-slate-900"
          }`}
        >
          Reset
        </button>
      </div>

      {/* WhatsApp / Telegram Fast PIN Login Tab */}
      {mode === "pin" && (
        <form onSubmit={handleSubmit} className="mt-4 space-y-3.5">
          <div className="rounded-2xl border border-teal-200/80 bg-gradient-to-r from-teal-50 to-emerald-50/50 p-3.5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-bold text-teal-950">Select Channel</span>
              <div className="flex gap-1.5">
                <button
                  type="button"
                  onClick={() => setPinChannel("whatsapp")}
                  className={`rounded-lg px-2.5 py-1 text-xs font-bold transition ${
                    pinChannel === "whatsapp"
                      ? "bg-emerald-700 text-white shadow-xs"
                      : "border border-slate-200 bg-white text-slate-700"
                  }`}
                >
                  WhatsApp 🟢
                </button>
                <button
                  type="button"
                  onClick={() => setPinChannel("telegram")}
                  className={`rounded-lg px-2.5 py-1 text-xs font-bold transition ${
                    pinChannel === "telegram"
                      ? "bg-sky-600 text-white shadow-xs"
                      : "border border-slate-200 bg-white text-slate-700"
                  }`}
                >
                  Telegram 🔵
                </button>
              </div>
            </div>

            <label className="mt-3 block">
              <span className="text-xs font-semibold text-slate-700">
                {pinChannel === "whatsapp"
                  ? "Phone Number (e.g. +91 98765 43210)"
                  : "Telegram Chat ID / Handle (e.g. tg:12345678)"}
              </span>
              <div className="mt-1 flex gap-2">
                <input
                  type="text"
                  required
                  value={pinHandle}
                  onChange={(e) => setPinHandle(e.target.value)}
                  placeholder={
                    pinChannel === "whatsapp" ? "+91-9876543210" : "tg:12345678"
                  }
                  className="flex min-h-[44px] w-full min-w-0 flex-1 rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-teal-600 focus:outline-none focus:ring-2 focus:ring-teal-600/20"
                />
                <button
                  type="button"
                  disabled={submitting}
                  onClick={handleRequestPin}
                  className="inline-flex min-h-[38px] shrink-0 items-center justify-center gap-1.5 rounded-xl bg-slate-900 px-3 text-xs font-bold text-white shadow-sm transition hover:bg-slate-800 disabled:pointer-events-none disabled:opacity-50"
                >
                  <Sparkles className="h-3.5 w-3.5" /> Get PIN
                </button>
              </div>
            </label>

            <label className="mt-3 block">
              <span className="text-xs font-semibold text-slate-700">
                6-Digit Portal PIN (received on {pinChannel})
              </span>
              <input
                type="text"
                maxLength={6}
                required
                value={pinCode}
                onChange={(e) => setPinCode(e.target.value)}
                placeholder="e.g. 482910"
                className={`${inputCls} text-center font-mono text-lg font-bold tracking-widest`}
              />
            </label>
          </div>

          <p className="text-xs text-slate-500">
            💡 <strong>Elderly-Friendly:</strong> No password or email needed. If you are a new
            user, clicking &quot;Get PIN&quot; automatically creates your patient profile!
          </p>

          <button
            type="submit"
            disabled={submitting || !pinCode.trim()}
            className="inline-flex min-h-[48px] w-full items-center justify-center gap-2 rounded-2xl bg-gradient-to-r from-teal-700 to-emerald-700 px-5 py-2.5 text-base font-bold text-white shadow-md transition hover:from-teal-800 hover:to-emerald-800 disabled:pointer-events-none disabled:opacity-50"
          >
            {submitting ? "Signing In..." : "Sign In with PIN →"}
          </button>
        </form>
      )}

      {/* Create Account Tab */}
      {mode === "register" && (
        <form onSubmit={handleSubmit} className="mt-4 space-y-3">
          <div className="grid gap-3 sm:grid-cols-3">
            <label className="block sm:col-span-2">
              <span className="text-xs font-semibold text-slate-700">Full Name *</span>
              <input
                type="text"
                required
                value={displayName}
                onChange={(e) => setDisplayName(e.target.value)}
                placeholder="e.g. Harsh Agarwal"
                className={inputCls}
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
                className={inputCls}
              />
            </label>
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <label className="block">
              <span className="text-xs font-semibold text-slate-700">Email Address *</span>
              <input
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="you@example.com"
                className={inputCls}
              />
            </label>
            <label className="block">
              <span className="text-xs font-semibold text-slate-700">Password (min 6 chars) *</span>
              <input
                type="password"
                required
                minLength={6}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="Min 6 characters"
                className={inputCls}
              />
            </label>
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <label className="block">
              <span className="text-xs font-semibold text-slate-700">Existing Conditions</span>
              <input
                type="text"
                value={conditions}
                onChange={(e) => setConditions(e.target.value)}
                placeholder="e.g. Hypertension, Diabetes"
                className={`${inputCls} text-xs`}
              />
            </label>
            <label className="block">
              <span className="text-xs font-semibold text-slate-700">Known Allergies</span>
              <input
                type="text"
                value={allergies}
                onChange={(e) => setAllergies(e.target.value)}
                placeholder="e.g. Penicillin, Sulfa"
                className={`${inputCls} text-xs`}
              />
            </label>
          </div>

          <label className="block">
            <span className="text-xs font-semibold text-slate-700">Family Emergency Contact</span>
            <input
              type="text"
              value={emergencyContact}
              onChange={(e) => setEmergencyContact(e.target.value)}
              placeholder="+91-9876543210 (or 112)"
              className={`${inputCls} text-xs`}
            />
          </label>

          <button
            type="submit"
            disabled={submitting}
            className="mt-2 inline-flex min-h-[48px] w-full items-center justify-center gap-2 rounded-2xl bg-teal-700 px-5 py-2.5 text-base font-bold text-white shadow-sm transition hover:bg-teal-800 disabled:pointer-events-none disabled:opacity-50"
          >
            {submitting ? "Creating Account..." : "Create Account & CareProfile"}
          </button>
        </form>
      )}

      {/* Email & Password Sign In Tab */}
      {mode === "login" && (
        <form onSubmit={handleSubmit} className="mt-4 space-y-3.5">
          <label className="block">
            <span className="text-xs font-semibold text-slate-700">Email Address *</span>
            <input
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="you@example.com"
              className={inputCls}
            />
          </label>
          <label className="block">
            <span className="text-xs font-semibold text-slate-700">Password *</span>
            <input
              type="password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="Your password"
              className={inputCls}
            />
          </label>

          <button
            type="submit"
            disabled={submitting}
            className="inline-flex min-h-[48px] w-full items-center justify-center gap-2 rounded-2xl bg-teal-700 px-5 py-2.5 text-base font-bold text-white shadow-sm transition hover:bg-teal-800 disabled:pointer-events-none disabled:opacity-50"
          >
            {submitting ? "Signing In..." : "Sign In with Email"}
          </button>
        </form>
      )}

      {/* Reset Password Tab */}
      {mode === "forgot" && (
        <form onSubmit={handleSubmit} className="mt-4 space-y-3">
          <label className="block">
            <span className="text-xs font-semibold text-slate-700">Account Email *</span>
            <input
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="you@example.com"
              className={inputCls}
            />
          </label>

          {resetRequested && (
            <>
              <label className="block">
                <span className="text-xs font-semibold text-slate-700">6-Digit Reset Code *</span>
                <input
                  type="text"
                  required
                  maxLength={6}
                  value={resetCode}
                  onChange={(e) => setResetCode(e.target.value)}
                  placeholder="e.g. 123456"
                  className={`${inputCls} text-center font-mono font-bold tracking-widest`}
                />
              </label>

              <label className="block">
                <span className="text-xs font-semibold text-slate-700">New Password *</span>
                <input
                  type="password"
                  required
                  minLength={6}
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  placeholder="Min 6 characters"
                  className={inputCls}
                />
              </label>
            </>
          )}

          <button
            type="submit"
            disabled={submitting}
            className="inline-flex min-h-[48px] w-full items-center justify-center gap-2 rounded-2xl bg-amber-700 px-5 py-2.5 text-base font-bold text-white shadow-sm transition hover:bg-amber-800 disabled:pointer-events-none disabled:opacity-50"
          >
            {submitting
              ? "Working..."
              : resetRequested
                ? "Update Password"
                : "Request 6-Digit Reset Code"}
          </button>
        </form>
      )}

      {/* Feedback / Errors / Notices */}
      {infoMsg && (
        <div className="mt-3 rounded-xl border border-teal-200 bg-teal-50 p-3 text-xs font-semibold text-teal-950">
          {infoMsg}
        </div>
      )}
      {error && (
        <div className="mt-3 rounded-xl border border-rose-300 bg-rose-50 p-3 text-xs font-semibold text-rose-900">
          {error}
        </div>
      )}
    </Modal>
  );
}
