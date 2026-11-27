"use client";

import { useState } from "react";
import {
  ExternalLink,
  Eye,
  EyeOff,
  KeyRound,
  MessageSquare,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import { Modal } from "@/components/Modal";
import type { AppLanguage } from "@/lib/types";

interface AuthPanelProps {
  defaultLanguage: AppLanguage;
  telegramBotUsername?: string;
  onBotUsernameSaved?: (username: string) => void;
  onAuthenticated: (
    token: string,
    user: { id: string; slug: string; display_name: string }
  ) => Promise<void>;
  onClose?: () => void;
}

export function AuthPanel({
  defaultLanguage,
  telegramBotUsername,
  onBotUsernameSaved,
  onAuthenticated,
  onClose,
}: AuthPanelProps) {
  const [mode, setMode] = useState<"pin" | "login" | "register" | "forgot">("pin");
  const [displayName, setDisplayName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [age, setAge] = useState("35");
  const [conditions, setConditions] = useState("");
  const [allergies, setAllergies] = useState("");
  const [emergencyContact, setEmergencyContact] = useState("");

  // Telegram / WhatsApp PIN mode state
  const [pinChannel, setPinChannel] = useState<"telegram" | "whatsapp">("telegram");
  const [pinHandle, setPinHandle] = useState("");
  const [pinCode, setPinCode] = useState("");
  const [showAdvancedPush, setShowAdvancedPush] = useState(false);
  const [botUsernameInput, setBotUsernameInput] = useState("");
  const [editingBotName, setEditingBotName] = useState(false);

  // Forgot password state
  const [resetRequested, setResetRequested] = useState(false);
  const [resetCode, setResetCode] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [showNewPassword, setShowNewPassword] = useState(false);

  const [infoMsg, setInfoMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  function switchMode(next: "pin" | "register" | "login" | "forgot") {
    setMode(next);
    setError(null);
    setInfoMsg(null);
    setPassword("");
    setShowPassword(false);
    setShowNewPassword(false);
    if (next !== "forgot") {
      setResetRequested(false);
      setResetCode("");
      setNewPassword("");
    }
  }

  async function handleRequestPin() {
    const handle = pinHandle.trim();
    if (!handle) {
      setError(
        pinChannel === "telegram"
          ? "Enter your Telegram Chat ID (e.g. 925189595) or just message 'LOGIN' directly to the CareRakho bot on Telegram."
          : "Enter your WhatsApp phone number (e.g. +91-9876543210)."
      );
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
      if (data.sent_live_telegram) {
        setInfoMsg(
          "Sent! Check your CareRakho Health Bot chat in Telegram for your 6-digit PIN or 1-Tap Login link."
        );
      } else {
        setInfoMsg(data.message || "PIN requested. Check your messaging app.");
      }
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
        if (!pin) {
          setError("Please enter the 6-digit PIN from Telegram or WhatsApp.");
          return;
        }
        if (pinChannel === "whatsapp" && !handle) {
          setError("Please enter your WhatsApp phone number along with the PIN.");
          return;
        }
        const res = await fetch("/api/v1/auth/channel-pin/login", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ channel: pinChannel, sender_handle: handle, pin }),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          setError(data.detail || "Invalid or expired PIN. Send 'LOGIN' to the bot for a fresh PIN.");
          return;
        }
        await onAuthenticated(data.token, data.user);
        onClose?.();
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
            setError(data.detail || "Could not send password reset code.");
            return;
          }
          setResetRequested(true);
          if (data.prototype_reset_code) {
            setResetCode(data.prototype_reset_code);
          }
          setInfoMsg(data.message || "Reset code sent.");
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
        setPassword("");
        setResetRequested(false);
        setShowNewPassword(false);
        setShowPassword(false);
        if (data.token && data.user) {
          await onAuthenticated(data.token, data.user);
          onClose?.();
          return;
        }
        setMode("login");
        setInfoMsg("Password updated cleanly! Enter your new password to sign in.");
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
      onClose?.();
    } finally {
      setSubmitting(false);
    }
  }

  const inputCls =
    "mt-1 flex min-h-[44px] w-full min-w-0 rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-teal-600 focus:outline-none focus:ring-2 focus:ring-teal-600/20 disabled:cursor-not-allowed disabled:opacity-50";

  return (
    <div>
      <div className="flex flex-col space-y-1.5 pr-6">
        <div className="flex items-center gap-2.5 text-teal-800">
          {mode === "pin" ? (
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-sky-100 text-sky-800">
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
                ? "Telegram / Chat PIN Login"
                : mode === "register"
                  ? "Create CareRakho Account"
                  : mode === "login"
                    ? "Email & Password Sign In"
                    : "Forgot / Reset Password"}
            </h2>
            <p className="text-xs text-slate-500">
              {mode === "pin"
                ? "Type 'LOGIN' in CareRakho Telegram Bot → enter your 6-digit PIN or tap the bot link."
                : "Salted PBKDF2-SHA256 secured patient & caregiver accounts."}
            </p>
          </div>
        </div>
      </div>

      {/* Auth Tabs */}
      <div className="mt-3.5 grid grid-cols-4 rounded-xl border border-slate-200 bg-slate-100 p-1 text-xs font-bold">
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

      {/* Telegram / WhatsApp PIN Tab (Simplified 2-Step Flow) */}
      {mode === "pin" && (
        <form onSubmit={handleSubmit} className="mt-4 space-y-3.5">
          <div className="rounded-2xl border border-sky-200/90 bg-gradient-to-br from-sky-50/80 via-teal-50/60 to-white p-4">
            <div className="space-y-2.5 text-xs text-slate-700">
              <p className="font-bold text-slate-900">
                Step 1: Get your 6-digit PIN inside Telegram
              </p>
              <p>
                Open <strong>CareRakho Health Bot</strong> in Telegram &amp; tap <strong>Start</strong> (or send <code className="rounded bg-sky-100 px-1.5 py-0.5 font-mono font-bold text-sky-900">LOGIN</code>). The bot immediately sends your PIN + a 1-Tap Auto-Login link!
              </p>
              {telegramBotUsername && !editingBotName ? (
                <div className="space-y-1.5">
                  <a
                    href={`https://t.me/${telegramBotUsername}?start=login`}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex min-h-[42px] w-full items-center justify-center gap-2 rounded-xl bg-sky-600 px-4 text-xs font-bold text-white shadow-sm transition hover:bg-sky-700"
                  >
                    <ExternalLink className="h-4 w-4" /> Open @{telegramBotUsername} in Telegram
                  </a>
                  <button
                    type="button"
                    onClick={() => {
                      setBotUsernameInput(telegramBotUsername);
                      setEditingBotName(true);
                    }}
                    className="text-[10px] font-semibold text-slate-500 underline hover:text-slate-800"
                  >
                    Wrong bot link? Change @{telegramBotUsername}
                  </button>
                </div>
              ) : (
                <div className="space-y-2 rounded-xl border border-sky-200 bg-white p-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-[11px] font-semibold text-slate-700">
                      Set your bot @username once for 1-tap opening:
                    </span>
                    <a
                      href="https://t.me"
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1 rounded-lg bg-sky-100 px-2.5 py-1 text-[11px] font-bold text-sky-900 hover:bg-sky-200"
                    >
                      <ExternalLink className="h-3 w-3" /> Open Telegram
                    </a>
                  </div>
                  <div className="flex gap-1.5">
                    <input
                      type="text"
                      value={botUsernameInput}
                      onChange={(e) => setBotUsernameInput(e.target.value)}
                      placeholder="e.g. carerakho_health_bot"
                      className="min-h-[36px] flex-1 rounded-lg border border-slate-300 bg-slate-50 px-2.5 text-xs text-slate-900"
                    />
                    <button
                      type="button"
                      disabled={submitting || botUsernameInput.trim().length < 3}
                      onClick={async () => {
                        setError(null);
                        setSubmitting(true);
                        try {
                          const res = await fetch("/api/v1/system/telegram-bot", {
                            method: "POST",
                            headers: { "Content-Type": "application/json" },
                            body: JSON.stringify({ bot_username: botUsernameInput.trim() }),
                          });
                          const data = await res.json().catch(() => ({}));
                          if (!res.ok) {
                            setError(data.detail || "Could not save bot username.");
                            return;
                          }
                          onBotUsernameSaved?.(data.telegram_bot_username);
                          setEditingBotName(false);
                        } finally {
                          setSubmitting(false);
                        }
                      }}
                      className="min-h-[36px] shrink-0 rounded-lg bg-sky-700 px-3 text-xs font-bold text-white hover:bg-sky-800 disabled:opacity-50"
                    >
                      Save Bot Link
                    </button>
                  </div>
                </div>
              )}
            </div>

            <label className="mt-4 block border-t border-sky-200/60 pt-3">
              <span className="text-xs font-bold text-slate-800">
                Step 2: Enter 6-Digit PIN *
              </span>
              <input
                type="text"
                inputMode="numeric"
                maxLength={6}
                required
                value={pinCode}
                onChange={(e) => setPinCode(e.target.value)}
                placeholder="e.g. 482910"
                className={`${inputCls} text-center font-mono text-xl font-bold tracking-widest`}
              />
            </label>

            <div className="mt-3">
              <button
                type="button"
                onClick={() => setShowAdvancedPush((prev) => !prev)}
                className="text-[11px] font-semibold text-teal-800 underline hover:text-teal-950"
              >
                {showAdvancedPush
                  ? "Hide Chat ID / WhatsApp options"
                  : "Already linked before? Push PIN directly to your Telegram ID or WhatsApp"}
              </button>

              {showAdvancedPush && (
                <div className="mt-2.5 space-y-2.5 rounded-xl border border-slate-200 bg-white p-3">
                  <div className="flex items-center justify-between">
                    <span className="text-[11px] font-bold text-slate-700">Channel</span>
                    <div className="flex gap-1.5">
                      <button
                        type="button"
                        onClick={() => {
                          setPinChannel("telegram");
                          setError(null);
                        }}
                        className={`rounded-lg px-2.5 py-1 text-[11px] font-bold transition ${
                          pinChannel === "telegram"
                            ? "bg-sky-600 text-white"
                            : "border border-slate-200 bg-slate-50 text-slate-700"
                        }`}
                      >
                        Telegram 🔵
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setPinChannel("whatsapp");
                          setError(null);
                        }}
                        className={`rounded-lg px-2.5 py-1 text-[11px] font-bold transition ${
                          pinChannel === "whatsapp"
                            ? "bg-emerald-700 text-white"
                            : "border border-slate-200 bg-slate-50 text-slate-700"
                        }`}
                      >
                        WhatsApp 🟢
                      </button>
                    </div>
                  </div>
                  <div className="flex gap-2">
                    <input
                      type="text"
                      required={pinChannel === "whatsapp"}
                      value={pinHandle}
                      onChange={(e) => setPinHandle(e.target.value)}
                      placeholder={
                        pinChannel === "telegram"
                          ? "Numeric Telegram ID (or linked @username)"
                          : "+91-9876543210"
                      }
                      className="flex min-h-[40px] w-full min-w-0 flex-1 rounded-xl border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-900 placeholder:text-slate-400 focus:border-teal-600 focus:outline-none"
                    />
                    <button
                      type="button"
                      disabled={submitting || !pinHandle.trim()}
                      onClick={handleRequestPin}
                      className="inline-flex min-h-[40px] shrink-0 items-center justify-center gap-1 rounded-xl bg-slate-900 px-3 text-xs font-bold text-white hover:bg-slate-800 disabled:opacity-50"
                    >
                      <Sparkles className="h-3.5 w-3.5" /> Send PIN
                    </button>
                  </div>
                </div>
              )}
            </div>
          </div>

          <button
            type="submit"
            disabled={submitting || !pinCode.trim()}
            className="inline-flex min-h-[48px] w-full items-center justify-center gap-2 rounded-2xl bg-gradient-to-r from-teal-700 to-emerald-700 px-5 py-2.5 text-base font-bold text-white shadow-md transition hover:from-teal-800 hover:to-emerald-800 disabled:pointer-events-none disabled:opacity-50"
          >
            {submitting ? "Verifying PIN..." : "Sign In with PIN →"}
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
              autoComplete="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="you@example.com"
              className={inputCls}
            />
          </label>
          <label className="block">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold text-slate-700">Password *</span>
              <button
                type="button"
                onClick={() => switchMode("forgot")}
                className="text-xs font-semibold text-teal-700 hover:underline"
              >
                Forgot password?
              </button>
            </div>
            <div className="relative mt-1">
              <input
                type={showPassword ? "text" : "password"}
                required
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="Your password"
                className="flex min-h-[44px] w-full min-w-0 rounded-xl border border-slate-300 bg-white py-2 pr-10 pl-3.5 text-sm text-slate-900 placeholder:text-slate-400 focus:border-teal-600 focus:outline-none focus:ring-2 focus:ring-teal-600/20"
              />
              <button
                type="button"
                aria-label={showPassword ? "Hide password" : "Show password"}
                onClick={() => setShowPassword((prev) => !prev)}
                className="absolute top-1/2 right-3 -translate-y-1/2 text-slate-500 hover:text-slate-800"
              >
                {showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
              </button>
            </div>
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
              <div className="relative mt-1">
                <input
                  type={showPassword ? "text" : "password"}
                  required
                  minLength={6}
                  autoComplete="new-password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="Min 6 characters"
                  className="flex min-h-[44px] w-full min-w-0 rounded-xl border border-slate-300 bg-white py-2 pr-10 pl-3.5 text-sm text-slate-900 placeholder:text-slate-400 focus:border-teal-600 focus:outline-none focus:ring-2 focus:ring-teal-600/20"
                />
                <button
                  type="button"
                  aria-label={showPassword ? "Hide password" : "Show password"}
                  onClick={() => setShowPassword((prev) => !prev)}
                  className="absolute top-1/2 right-3 -translate-y-1/2 text-slate-500 hover:text-slate-800"
                >
                  {showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                </button>
              </div>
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
                <div className="relative mt-1">
                  <input
                    type={showNewPassword ? "text" : "password"}
                    required
                    minLength={6}
                    autoComplete="new-password"
                    value={newPassword}
                    onChange={(e) => setNewPassword(e.target.value)}
                    placeholder="Min 6 characters"
                    className="flex min-h-[44px] w-full min-w-0 rounded-xl border border-slate-300 bg-white py-2 pr-10 pl-3.5 text-sm text-slate-900 placeholder:text-slate-400 focus:border-teal-600 focus:outline-none focus:ring-2 focus:ring-teal-600/20"
                  />
                  <button
                    type="button"
                    aria-label={showNewPassword ? "Hide new password" : "Show new password"}
                    onClick={() => setShowNewPassword((prev) => !prev)}
                    className="absolute top-1/2 right-3 -translate-y-1/2 text-slate-500 hover:text-slate-800"
                  >
                    {showNewPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                  </button>
                </div>
              </label>
            </>
          )}

          <button
            type="submit"
            disabled={submitting}
            className="inline-flex min-h-[48px] w-full items-center justify-center gap-2 rounded-2xl bg-amber-700 px-5 py-2.5 text-base font-bold text-white shadow-sm transition hover:bg-amber-800 disabled:pointer-events-none disabled:opacity-50"
          >
            {submitting
              ? "Sending..."
              : resetRequested
                ? "Update Password"
                : "Send 6-Digit Reset Code"}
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
    </div>
  );
}

interface AuthModalProps {
  open: boolean;
  defaultLanguage: AppLanguage;
  telegramBotUsername?: string;
  onBotUsernameSaved?: (username: string) => void;
  onClose: () => void;
  onAuthenticated: (
    token: string,
    user: { id: string; slug: string; display_name: string }
  ) => Promise<void>;
}

export function AuthModal({
  open,
  defaultLanguage,
  telegramBotUsername,
  onBotUsernameSaved,
  onClose,
  onAuthenticated,
}: AuthModalProps) {
  return (
    <Modal open={open} onClose={onClose} className="max-w-md sm:max-w-lg">
      <AuthPanel
        defaultLanguage={defaultLanguage}
        telegramBotUsername={telegramBotUsername}
        onBotUsernameSaved={onBotUsernameSaved}
        onAuthenticated={onAuthenticated}
        onClose={onClose}
      />
    </Modal>
  );
}
