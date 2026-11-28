"use client";

import { useRef, useState } from "react";
import {
  Bell,
  BellRing,
  CheckCircle2,
  HelpCircle,
  Mic,
  MicOff,
  PhoneCall,
  Pill,
  Send,
  Share2,
  Sparkles,
  Volume2,
  XCircle,
} from "lucide-react";
import { speakCareMessage } from "@/lib/careAlerts";
import type { AppLanguage, DoseEventItem, TodayCareResponse, VoiceTurnResponse } from "@/lib/types";

interface VoiceTabProps {
  language: AppLanguage;
  todayData: TodayCareResponse | null;
  groqEnabled: boolean;
  notificationsEnabled?: boolean;
  shareNotice?: string | null;
  onEnableNotifications?: () => Promise<void>;
  onTriggerCareCall?: () => void;
  onShareApp?: () => Promise<void>;
  onOpenFamilyMoments?: () => void;
  onVoiceText: (text: string) => Promise<VoiceTurnResponse | null>;
  onVoiceAudio: (blob: Blob) => Promise<VoiceTurnResponse | null>;
  onDoseAction: (doseId: string, action: "confirm" | "miss") => Promise<void>;
  lastVoiceReply: VoiceTurnResponse | null;
}

const QUICK_SCENARIOS = [
  { label: "💊 Aaj kaunsi dawai?", text: "Aap kaun si dawai le rahe hain?", tone: "teal" },
  { label: "🍲 Abhi khana khalu?", text: "Abhi khana khalu?", tone: "teal" },
  { label: "✓ Dawai le li", text: "Haan, subah ki dawai le li", tone: "teal" },
  { label: "🚨 Chakkar / Emergency", text: "Dawai lene ke baad chakkar aa rahe hain", tone: "red" },
] as const;

export function VoiceTab({
  language,
  todayData,
  groqEnabled,
  notificationsEnabled = false,
  shareNotice,
  onEnableNotifications,
  onTriggerCareCall,
  onShareApp,
  onOpenFamilyMoments,
  onVoiceText,
  onVoiceAudio,
  onDoseAction,
  lastVoiceReply,
}: VoiceTabProps) {
  const [listening, setListening] = useState(false);
  const [inputText, setInputText] = useState("");
  const [micHint, setMicHint] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<Blob[]>([]);

  function speakOut(text: string) {
    speakCareMessage(text, language);
  }

  async function handleTextSubmit(textToSend: string) {
    const clean = textToSend.trim();
    if (!clean || busy) return;
    setBusy(true);
    setMicHint(null);
    try {
      const reply = await onVoiceText(clean);
      if (reply) {
        const spoken = language === "en" ? reply.reply_en : reply.reply_hi;
        speakOut(spoken);
      }
      setInputText("");
    } finally {
      setBusy(false);
    }
  }

  async function toggleMic() {
    if (listening) {
      if (mediaRecorderRef.current && mediaRecorderRef.current.state !== "inactive") {
        mediaRecorderRef.current.stop();
      }
      setListening(false);
      return;
    }

    setMicHint(null);

    // If Groq Whisper is enabled, record real audio blob and send to backend STT
    if (groqEnabled && typeof navigator !== "undefined" && navigator.mediaDevices) {
      try {
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        const recorder = new MediaRecorder(stream);
        chunksRef.current = [];
        recorder.ondataavailable = (e) => {
          if (e.data.size > 0) chunksRef.current.push(e.data);
        };
        recorder.onstop = async () => {
          stream.getTracks().forEach((t) => t.stop());
          const blob = new Blob(chunksRef.current, { type: "audio/webm" });
          setBusy(true);
          try {
            const reply = await onVoiceAudio(blob);
            if (reply) {
              speakOut(language === "en" ? reply.reply_en : reply.reply_hi);
            }
          } finally {
            setBusy(false);
          }
        };
        mediaRecorderRef.current = recorder;
        recorder.start();
        setListening(true);
        setMicHint("Sun raha hoon... dubara tap karke bhejein (Listening — tap again to send).");
        return;
      } catch {
        setMicHint("Mic permission denied. Use quick voice buttons or type below.");
      }
    }

    // Zero-key mode: use browser Web Speech API when supported
    const win = window as unknown as {
      SpeechRecognition?: new () => {
        lang: string;
        interimResults: boolean;
        onresult: (ev: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void;
        onerror: () => void;
        onend: () => void;
        start: () => void;
      };
      webkitSpeechRecognition?: new () => {
        lang: string;
        interimResults: boolean;
        onresult: (ev: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void;
        onerror: () => void;
        onend: () => void;
        start: () => void;
      };
    };
    const SpeechCtor = win.SpeechRecognition || win.webkitSpeechRecognition;
    if (!SpeechCtor) {
      setMicHint(
        "Voice microphone is not supported in this browser — tap any quick question or type below."
      );
      return;
    }

    const recognition = new SpeechCtor();
    recognition.lang = language === "en" ? "en-IN" : "hi-IN";
    recognition.interimResults = false;
    setListening(true);
    setMicHint("Boliye (Speak in Hindi, Hinglish, or English)...");

    recognition.onresult = async (event) => {
      const spoken = event.results[0]?.[0]?.transcript || "";
      setListening(false);
      if (spoken) {
        await handleTextSubmit(spoken);
      }
    };
    recognition.onerror = () => {
      setListening(false);
      setMicHint("Could not capture speech. Try a quick voice button or type below.");
    };
    recognition.onend = () => {
      setListening(false);
    };
    recognition.start();
  }

  function renderStatusBadge(status: DoseEventItem["status"]) {
    if (status === "confirmed_intake") {
      return (
        <span className="inline-flex items-center gap-1 rounded-full bg-emerald-100 px-3 py-1 text-xs font-bold text-emerald-800">
          <CheckCircle2 className="h-3.5 w-3.5" /> Confirmed ✓
        </span>
      );
    }
    if (status === "reported_missed") {
      return (
        <span className="inline-flex items-center gap-1 rounded-full bg-rose-100 px-3 py-1 text-xs font-bold text-rose-800">
          <XCircle className="h-3.5 w-3.5" /> Missed
        </span>
      );
    }
    return (
      <span className="inline-flex items-center gap-1 rounded-full bg-amber-100 px-3 py-1 text-xs font-bold text-amber-900">
        <HelpCircle className="h-3.5 w-3.5" />{" "}
        {status === "unconfirmed_intake" ? "Unconfirmed" : "Scheduled"}
      </span>
    );
  }

  const profileName = todayData?.care_profile.display_name || "Patient";

  return (
    <div className="space-y-6">
      {/* Daily Habit Bar: Free Notifications, Free Care Call & 1-Tap Share */}
      <section className="rounded-3xl border border-teal-200/80 bg-white p-4 shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-2.5">
          <div className="text-xs text-slate-600">
            <span className="font-extrabold text-slate-900">Daily Reminders &amp; Care Call</span>{" "}
            <span className="hidden sm:inline">• Free voice alarms, notifications &amp; family sharing</span>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {onEnableNotifications && (
              <button
                type="button"
                onClick={() => void onEnableNotifications()}
                className={`inline-flex min-h-[36px] items-center gap-1.5 rounded-xl px-3 text-xs font-bold transition ${
                  notificationsEnabled
                    ? "bg-emerald-100 text-emerald-900 hover:bg-emerald-200"
                    : "border border-amber-300 bg-amber-50 text-amber-950 hover:bg-amber-100"
                }`}
              >
                {notificationsEnabled ? (
                  <>
                    <BellRing className="h-3.5 w-3.5" /> Reminders On ✓
                  </>
                ) : (
                  <>
                    <Bell className="h-3.5 w-3.5" /> Enable Notifications
                  </>
                )}
              </button>
            )}
            {onTriggerCareCall && (
              <button
                type="button"
                onClick={onTriggerCareCall}
                className="inline-flex min-h-[36px] items-center gap-1.5 rounded-xl bg-teal-700 px-3 text-xs font-bold text-white shadow-2xs transition hover:bg-teal-800"
              >
                <PhoneCall className="h-3.5 w-3.5" /> Ring Care Call
              </button>
            )}
            {onShareApp && (
              <button
                type="button"
                onClick={() => void onShareApp()}
                className="inline-flex min-h-[36px] items-center gap-1.5 rounded-xl border border-sky-300 bg-sky-50 px-3 text-xs font-bold text-sky-900 transition hover:bg-sky-100"
              >
                <Share2 className="h-3.5 w-3.5" /> Share App
              </button>
            )}
          </div>
        </div>
        {shareNotice && (
          <p className="mt-2 rounded-xl bg-sky-50 px-3 py-1.5 text-xs font-semibold text-sky-900">
            {shareNotice}
          </p>
        )}
      </section>

      {/* Elderly-First Voice Companion Card */}
      <section className="relative overflow-hidden rounded-[32px] border border-teal-200/90 bg-gradient-to-b from-teal-50/50 via-white to-emerald-50/30 p-6 shadow-md shadow-teal-900/5">
        <div className="flex flex-col items-center text-center">
          <div className="inline-flex items-center gap-1.5 rounded-full bg-teal-100/80 px-3 py-1 text-xs font-bold text-teal-800">
            <Sparkles className="h-3.5 w-3.5 text-teal-600" />
            <span>Voice Medicine Assistant</span>
          </div>

          <p className="mt-3 text-lg font-bold text-slate-800 sm:text-xl">
            {language === "en"
              ? `Namaste ${profileName}! Tap the mic and speak naturally.`
              : `Namaste ${profileName} ji! Mic dabakar apni bhasha mein bolein.`}
          </p>
          <p className="mt-0.5 text-xs text-slate-500">
            Hindi • Hinglish • English • Instant spoken answers for your medicines
          </p>

          <button
            type="button"
            onClick={toggleMic}
            disabled={busy}
            className={`mt-6 flex h-28 w-28 items-center justify-center rounded-full shadow-2xl transition-all duration-300 active:scale-95 ${
              listening
                ? "animate-pulse bg-rose-600 text-white ring-8 ring-rose-200"
                : "bg-gradient-to-tr from-teal-700 via-emerald-600 to-teal-800 text-white ring-8 ring-teal-100/70 hover:from-teal-800 hover:to-emerald-700 animate-pulse-glow"
            }`}
            aria-label="Tap to speak"
          >
            {listening ? <MicOff className="h-11 w-11" /> : <Mic className="h-11 w-11" />}
          </button>

          <span className="mt-3.5 text-base font-extrabold text-teal-950">
            {busy
              ? "Soch raha hoon (Processing)..."
              : listening
                ? "Sun raha hoon... Tap to stop"
                : "Boliye (Tap to Speak)"}
          </span>

          {micHint && (
            <p className="mt-2 rounded-xl bg-slate-100 px-4 py-2 text-xs font-semibold text-slate-700">
              {micHint}
            </p>
          )}
        </div>

        {/* Typed Hinglish Fallback */}
        <form
          onSubmit={(e) => {
            e.preventDefault();
            handleTextSubmit(inputText);
          }}
          className="mt-6 flex flex-col gap-2 sm:flex-row"
        >
          <input
            type="text"
            value={inputText}
            onChange={(e) => setInputText(e.target.value)}
            placeholder="Type or ask in Hindi / Hinglish / English (e.g. Aaj kaunsi dawai leni hai?)..."
            className="flex min-h-[48px] w-full min-w-0 flex-1 rounded-2xl border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-900 placeholder:text-slate-400 shadow-2xs focus:border-teal-600 focus:outline-none focus:ring-2 focus:ring-teal-600/20"
          />
          <button
            type="submit"
            disabled={busy || !inputText.trim()}
            className="inline-flex min-h-[48px] w-full items-center justify-center gap-2 whitespace-nowrap rounded-2xl bg-teal-700 px-5 py-2.5 text-sm font-bold text-white shadow-xs transition hover:bg-teal-800 disabled:pointer-events-none disabled:opacity-50 active:scale-[0.99] sm:w-auto"
          >
            <Send className="h-4 w-4" /> Send Query
          </button>
        </form>

        {/* Minimal Quick Commands */}
        <div className="mt-4 pt-3.5 border-t border-slate-200/60">
          <p className="mb-2 text-[11px] font-bold uppercase tracking-wider text-slate-500">
            Quick Commands
          </p>
          <div className="flex flex-wrap gap-2">
            {QUICK_SCENARIOS.map((s) => (
              <button
                key={s.text}
                type="button"
                disabled={busy}
                onClick={() => handleTextSubmit(s.text)}
                className={`min-h-[38px] rounded-xl border px-3 py-1.5 text-xs font-semibold transition-all hover:-translate-y-0.5 hover:shadow-xs active:translate-y-0 ${
                  s.tone === "red"
                    ? "border-rose-200 bg-rose-50 text-rose-900 hover:bg-rose-100"
                    : "border-teal-200 bg-teal-50 text-teal-900 hover:bg-teal-100"
                }`}
              >
                {s.label}
              </button>
            ))}
          </div>
        </div>

        {/* Spoken Readback Card */}
        {lastVoiceReply && (
          <div className="mt-6 rounded-2xl border border-teal-200 bg-gradient-to-r from-teal-50/70 to-emerald-50/50 p-4 shadow-xs">
            <div className="flex items-start justify-between gap-3">
              <div>
                <p className="text-[11px] font-bold uppercase tracking-wider text-teal-800">
                  You asked: &ldquo;{lastVoiceReply.transcript}&rdquo;
                </p>
                <p className="mt-1.5 text-base font-bold text-slate-900 leading-snug">
                  {language === "en" ? lastVoiceReply.reply_en : lastVoiceReply.reply_hi}
                </p>
                {language === "hinglish" && (
                  <p className="mt-1 text-xs text-slate-600 font-medium">
                    {lastVoiceReply.reply_en}
                  </p>
                )}
              </div>
              <button
                type="button"
                onClick={() =>
                  speakOut(language === "en" ? lastVoiceReply.reply_en : lastVoiceReply.reply_hi)
                }
                className="inline-flex min-h-[40px] min-w-[40px] items-center justify-center rounded-xl border border-teal-300 bg-white text-teal-800 shadow-2xs hover:bg-teal-50"
                title="Read aloud"
              >
                <Volume2 className="h-5 w-5" />
              </button>
            </div>
            {lastVoiceReply.notice && (
              <p className="mt-2 text-xs font-semibold text-amber-900 bg-amber-100/70 rounded-lg p-2">
                ⚠️ {lastVoiceReply.notice}
              </p>
            )}
          </div>
        )}
      </section>

      {/* Today's Medications List */}
      <section className="rounded-[32px] border border-slate-200/80 bg-white p-6 shadow-sm">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-teal-100 text-teal-800">
              <Pill className="h-5 w-5" />
            </div>
            <div>
              <h2 className="text-xl font-extrabold text-slate-900">
                Today&apos;s Doses (Aaj Ki Dawai)
              </h2>
              <p className="text-xs text-slate-500">
                Checked against your allergies &amp; active prescriptions
              </p>
            </div>
          </div>
          <span className="inline-flex items-center gap-1 rounded-full border border-slate-300 bg-transparent px-3 py-1 text-xs font-bold text-slate-700">
            {todayData?.doses.filter((d) => d.status === "confirmed_intake").length ?? 0}/
            {todayData?.doses.length ?? 0} Confirmed
          </span>
        </div>

        {todayData?.active_regimens.some(
          (r) => r.remaining_units !== null && r.remaining_units <= 3
        ) && (
          <div className="mt-4 rounded-2xl border border-amber-300 bg-amber-50 px-4 py-2.5 text-xs font-bold text-amber-950">
            ⚠️ Refill Reminder:{" "}
            {todayData.active_regimens
              .filter((r) => r.remaining_units !== null && r.remaining_units <= 3)
              .map((r) => `${r.brand_name} (${r.remaining_units} left)`)
              .join(", ")}
          </div>
        )}

        <div className="mt-5 space-y-3.5">
          {todayData?.doses.map((dose) => {
            const isMorning = dose.slot_label.toLowerCase().includes("morning");
            const isAfternoon = dose.slot_label.toLowerCase().includes("afternoon");

            return (
              <div
                key={dose.id}
                className={`flex flex-col justify-between gap-4 rounded-2xl border p-4.5 transition sm:flex-row sm:items-center ${
                  isMorning
                    ? "border-amber-200 bg-gradient-to-r from-amber-50/40 via-white to-amber-50/20"
                    : isAfternoon
                      ? "border-sky-200 bg-gradient-to-r from-sky-50/40 via-white to-sky-50/20"
                      : "border-indigo-200 bg-gradient-to-r from-indigo-50/40 via-white to-indigo-50/20"
                }`}
              >
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <span
                      className={`rounded-lg px-2.5 py-1 text-xs font-bold ${
                        isMorning
                          ? "bg-amber-100 text-amber-900"
                          : isAfternoon
                            ? "bg-sky-100 text-sky-900"
                            : "bg-indigo-100 text-indigo-900"
                      }`}
                    >
                      {isMorning ? "🌅 Morning" : isAfternoon ? "☀️ Afternoon" : "🌙 Night"} •{" "}
                      {dose.scheduled_time_label}
                    </span>
                    {renderStatusBadge(dose.status)}
                  </div>

                  <h3 className="mt-2 text-lg font-extrabold text-slate-900">
                    {dose.brand_name}{" "}
                    <span className="text-xs font-normal text-slate-500">
                      ({dose.salts.join(" + ")})
                    </span>
                  </h3>

                  <p className="text-sm font-medium text-slate-700">
                    {language === "en" ? dose.purpose_en : dose.purpose_hi}
                  </p>

                  <p className="mt-0.5 text-xs text-slate-500">
                    🍽️ Timing: <span className="font-semibold text-slate-700">{dose.timing_instruction}</span>
                  </p>
                </div>

                <div className="flex w-full gap-2 sm:w-auto">
                  <button
                    type="button"
                    onClick={() => onDoseAction(dose.id, "confirm")}
                    className="min-h-[46px] flex-1 rounded-xl bg-emerald-700 px-4 text-xs font-extrabold text-white shadow-xs transition hover:bg-emerald-800 active:scale-95 sm:flex-initial sm:text-sm"
                  >
                    ✓ Haan, Le Li
                  </button>
                  <button
                    type="button"
                    onClick={() => onDoseAction(dose.id, "miss")}
                    className="min-h-[46px] flex-1 rounded-xl border border-rose-300 bg-rose-50 px-4 text-xs font-extrabold text-rose-800 transition hover:bg-rose-100 active:scale-95 sm:flex-initial sm:text-sm"
                  >
                    ✕ Missed
                  </button>
                </div>
              </div>
            );
          })}

          {(!todayData || todayData.doses.length === 0) && (
            <div className="rounded-2xl border border-dashed border-slate-300 p-8 text-center text-sm font-medium text-slate-500">
              No scheduled doses for today yet. Upload a prescription to activate the schedule!
            </div>
          )}
        </div>
      </section>

      {/* Warm Family Connection Prompt */}
      {onOpenFamilyMoments && (
        <section className="rounded-[28px] border border-amber-200/90 bg-gradient-to-r from-amber-50 via-orange-50/70 to-rose-50/60 p-4 shadow-xs sm:p-5">
          <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
            <div>
              <p className="text-xs font-extrabold uppercase tracking-wider text-amber-900">
                💛 Apno Se Judein • Daily Family Story
              </p>
              <p className="mt-0.5 text-sm font-bold text-slate-900">
                How was your day today? Share a short memory about your kids, hum a 1-min song, or send a reunion reminder.
              </p>
            </div>
            <button
              type="button"
              onClick={onOpenFamilyMoments}
              className="inline-flex min-h-[42px] shrink-0 items-center justify-center gap-1.5 rounded-2xl bg-amber-600 px-4 text-xs font-extrabold text-white shadow-xs transition hover:bg-amber-700"
            >
              <Sparkles className="h-4 w-4" /> Share Story / Song
            </button>
          </div>
        </section>
      )}

      {/* 24x7 Helpline & Family Emergency Strip */}
      <section className="rounded-[32px] border border-rose-200/90 bg-gradient-to-r from-rose-50/80 via-white to-rose-50/60 p-5 shadow-sm sm:p-6">
        <div className="flex items-center gap-2.5 text-rose-950">
          <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-rose-600 text-white shadow-sm">
            <PhoneCall className="h-5 w-5" />
          </div>
          <div>
            <h2 className="text-base font-extrabold sm:text-lg">
              24×7 India Emergency &amp; Medical Helplines
            </h2>
            <p className="text-xs text-rose-800">
              1-tap direct dial for ambulance, police emergency, and family contact.
            </p>
          </div>
        </div>

        <div className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-4">
          <a
            href="tel:112"
            className="inline-flex min-h-[46px] items-center justify-center gap-1.5 rounded-2xl bg-rose-600 px-3 text-xs font-bold text-white shadow-sm transition hover:bg-rose-700 active:scale-95"
          >
            <PhoneCall className="h-4 w-4" /> 112 National SOS
          </a>
          <a
            href="tel:108"
            className="inline-flex min-h-[46px] items-center justify-center gap-1.5 rounded-2xl bg-white px-3 text-xs font-bold text-rose-900 ring-1 ring-rose-300 transition hover:bg-rose-100 active:scale-95"
          >
            <PhoneCall className="h-4 w-4" /> 108 Ambulance
          </a>
          <a
            href="tel:104"
            className="inline-flex min-h-[46px] items-center justify-center gap-1.5 rounded-2xl bg-white px-3 text-xs font-bold text-slate-900 ring-1 ring-slate-300 transition hover:bg-slate-100 active:scale-95"
          >
            <PhoneCall className="h-4 w-4" /> 104 Medical Advice
          </a>
          {todayData?.care_profile.emergency_contact && (
            <a
              href={`tel:${todayData.care_profile.emergency_contact}`}
              className="inline-flex min-h-[46px] items-center justify-center gap-1.5 rounded-2xl bg-teal-700 px-3 text-xs font-bold text-white shadow-sm transition hover:bg-teal-800 active:scale-95"
            >
              <PhoneCall className="h-4 w-4" /> Family SOS
            </a>
          )}
        </div>
      </section>
    </div>
  );
}
