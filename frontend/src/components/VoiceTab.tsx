"use client";

import { useRef, useState } from "react";
import { Mic, MicOff, PhoneCall, Volume2, CheckCircle2, XCircle, HelpCircle, Send } from "lucide-react";
import type { AppLanguage, DoseEventItem, TodayCareResponse, VoiceTurnResponse } from "@/lib/types";

interface VoiceTabProps {
  language: AppLanguage;
  todayData: TodayCareResponse | null;
  groqEnabled: boolean;
  onVoiceText: (text: string) => Promise<VoiceTurnResponse | null>;
  onVoiceAudio: (blob: Blob) => Promise<VoiceTurnResponse | null>;
  onDoseAction: (doseId: string, action: "confirm" | "miss") => Promise<void>;
  lastVoiceReply: VoiceTurnResponse | null;
}

const QUICK_SCENARIOS = [
  { label: '"Aaj kaunsi dawai leni hai?"', text: "Aaj kaunsi dawai leni hai?", tone: "teal" },
  { label: '"Abhi khana khalu?"', text: "Abhi khana khalu?", tone: "teal" },
  { label: '"Haan, subah ki dawai le li"', text: "Haan, subah ki dawai le li", tone: "teal" },
  { label: '"Aaj goli lena bhool gaya"', text: "Aaj goli lena bhool gaya", tone: "amber" },
  { label: '"Shayad baad mein lungi"', text: "Shayad baad mein lungi", tone: "slate" },
  { label: '"Dawai ke baad chakkar aa rahe hain"', text: "Dawai lene ke baad chakkar aa rahe hain", tone: "red" },
  { label: '"Acidity ho toh kya karu?"', text: "Acidity ho toh kya karu?", tone: "slate" },
  { label: '"Mujhe ye prescription samjha do"', text: "Mujhe ye prescription samjha do", tone: "teal" },
] as const;

export function VoiceTab({
  language,
  todayData,
  groqEnabled,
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
    if (typeof window === "undefined" || !("speechSynthesis" in window)) return;
    window.speechSynthesis.cancel();
    const utter = new SpeechSynthesisUtterance(text);
    utter.lang = language === "en" ? "en-IN" : "hi-IN";
    utter.rate = 0.95;
    window.speechSynthesis.speak(utter);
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
        "Browser Web Speech unavailable here & GROQ_API_KEY not set — tap any quick Hinglish voice scenario or type below."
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
        <span className="inline-flex items-center gap-1 rounded-full bg-emerald-100 px-3 py-1 text-sm font-semibold text-emerald-800">
          <CheckCircle2 className="h-4 w-4" /> Confirmed
        </span>
      );
    }
    if (status === "reported_missed") {
      return (
        <span className="inline-flex items-center gap-1 rounded-full bg-rose-100 px-3 py-1 text-sm font-semibold text-rose-800">
          <XCircle className="h-4 w-4" /> Missed
        </span>
      );
    }
    return (
      <span className="inline-flex items-center gap-1 rounded-full bg-amber-100 px-3 py-1 text-sm font-semibold text-amber-900">
        <HelpCircle className="h-4 w-4" />{" "}
        {status === "unconfirmed_intake" ? "Unconfirmed" : "Scheduled"}
      </span>
    );
  }

  const profileName = todayData?.care_profile.display_name || "Loading...";

  return (
    <div className="space-y-6">
      {/* Elderly-First Voice Companion Card */}
      <section className="rounded-3xl border border-teal-200 bg-white p-6 shadow-sm">
        <div className="flex flex-col items-center text-center">
          <p className="text-lg font-medium text-slate-700">
            {language === "en"
              ? `Namaste ${profileName}! Tap the mic and speak naturally.`
              : `Namaste ${profileName} ji! Mic dabakar apni bhasha mein bolein.`}
          </p>

          <button
            type="button"
            onClick={toggleMic}
            disabled={busy}
            className={`mt-5 flex h-28 w-28 items-center justify-center rounded-full shadow-lg transition active:scale-95 ${
              listening
                ? "animate-pulse bg-rose-600 text-white ring-8 ring-rose-100"
                : "bg-teal-700 text-white ring-8 ring-teal-50 hover:bg-teal-800"
            }`}
            aria-label="Tap to speak"
          >
            {listening ? <MicOff className="h-11 w-11" /> : <Mic className="h-11 w-11" />}
          </button>

          <span className="mt-3 text-base font-semibold text-teal-900">
            {busy
              ? "Processing..."
              : listening
                ? "Listening... Tap to stop"
                : "Boliye (Tap to Speak)"}
          </span>

          {micHint && (
            <p className="mt-2 rounded-xl bg-slate-100 px-4 py-2 text-sm text-slate-700">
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
          className="mt-5 flex flex-col gap-2 sm:flex-row"
        >
          <input
            type="text"
            value={inputText}
            onChange={(e) => setInputText(e.target.value)}
            placeholder="Ask or log in Hindi / Hinglish / English..."
            className="min-h-[48px] w-full min-w-0 flex-1 rounded-2xl border border-slate-300 px-4 text-base text-slate-900 focus:border-teal-600 focus:outline-none"
          />
          <button
            type="submit"
            disabled={busy || !inputText.trim()}
            className="inline-flex min-h-[48px] w-full items-center justify-center gap-2 rounded-2xl bg-slate-900 px-5 font-semibold text-white hover:bg-slate-800 disabled:opacity-50 sm:w-auto"
          >
            <Send className="h-4 w-4" /> Send
          </button>
        </form>

        {/* 1-Tap Quick Hinglish Voice Demo Scenarios */}
        <div className="mt-5">
          <p className="mb-2 text-sm font-semibold uppercase tracking-wide text-slate-500">
            Quick Voice Test Scenarios (Works Zero-Key & No-Mic)
          </p>
          <div className="flex flex-wrap gap-2">
            {QUICK_SCENARIOS.map((s) => (
              <button
                key={s.text}
                type="button"
                disabled={busy}
                onClick={() => handleTextSubmit(s.text)}
                className={`min-h-[44px] rounded-xl border px-3.5 py-2 text-sm font-medium transition ${
                  s.tone === "red"
                    ? "border-rose-200 bg-rose-50 text-rose-900 hover:bg-rose-100"
                    : s.tone === "amber"
                      ? "border-amber-200 bg-amber-50 text-amber-900 hover:bg-amber-100"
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
          <div className="mt-6 rounded-2xl border border-slate-200 bg-slate-50 p-4">
            <div className="flex items-start justify-between gap-3">
              <div>
                <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                  Heard: &ldquo;{lastVoiceReply.transcript}&rdquo; • Intent:{" "}
                  <span className="text-teal-700">{lastVoiceReply.intent}</span>
                </p>
                <p className="mt-1.5 text-lg font-medium text-slate-900">
                  {language === "en" ? lastVoiceReply.reply_en : lastVoiceReply.reply_hi}
                </p>
                {language === "hinglish" && (
                  <p className="mt-1 text-sm text-slate-600">{lastVoiceReply.reply_en}</p>
                )}
              </div>
              <button
                type="button"
                onClick={() =>
                  speakOut(language === "en" ? lastVoiceReply.reply_en : lastVoiceReply.reply_hi)
                }
                className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-xl border border-slate-300 bg-white text-slate-700 hover:bg-slate-100"
                title="Read aloud"
              >
                <Volume2 className="h-5 w-5" />
              </button>
            </div>
            {lastVoiceReply.notice && (
              <p className="mt-2 text-xs text-amber-800">{lastVoiceReply.notice}</p>
            )}
          </div>
        )}
      </section>

      {/* Today's Medications List */}
      <section className="rounded-3xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex items-center justify-between">
          <h2 className="text-xl font-bold text-slate-900">Today&apos;s Doses (Aaj Ki Dawai)</h2>
          <span className="text-sm text-slate-500">
            {todayData?.doses.filter((d) => d.status === "confirmed_intake").length ?? 0}/
            {todayData?.doses.length ?? 0} Confirmed
          </span>
        </div>

        {todayData?.active_regimens.some(
          (r) => r.remaining_units !== null && r.remaining_units <= 3
        ) && (
          <div className="mt-3 rounded-2xl border border-amber-300 bg-amber-50 px-4 py-2.5 text-sm font-medium text-amber-950">
            Refill Reminder:{" "}
            {todayData.active_regimens
              .filter((r) => r.remaining_units !== null && r.remaining_units <= 3)
              .map((r) => `${r.brand_name} (${r.remaining_units} left)`)
              .join(", ")}
          </div>
        )}

        <div className="mt-4 space-y-3">
          {todayData?.doses.map((dose) => (
            <div
              key={dose.id}
              className="flex flex-col justify-between gap-4 rounded-2xl border border-slate-200 p-4 sm:flex-row sm:items-center"
            >
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="rounded-lg bg-slate-100 px-2.5 py-1 text-sm font-semibold text-slate-700">
                    {dose.scheduled_time_label} ({dose.slot_label})
                  </span>
                  {renderStatusBadge(dose.status)}
                </div>
                <h3 className="mt-2 text-lg font-bold text-slate-900">
                  {dose.brand_name}{" "}
                  <span className="text-sm font-normal text-slate-500">
                    ({dose.salts.join(" + ")})
                  </span>
                </h3>
                <p className="text-base text-slate-700">
                  {language === "en" ? dose.purpose_en : dose.purpose_hi}
                </p>
                <p className="text-sm text-slate-500">Timing: {dose.timing_instruction}</p>
              </div>

              <div className="flex w-full gap-2 sm:w-auto">
                <button
                  type="button"
                  onClick={() => onDoseAction(dose.id, "confirm")}
                  className="min-h-[48px] flex-1 rounded-xl bg-emerald-700 px-4 text-sm font-semibold text-white hover:bg-emerald-800 sm:flex-initial sm:text-base"
                >
                  ✓ Haan, Le Li
                </button>
                <button
                  type="button"
                  onClick={() => onDoseAction(dose.id, "miss")}
                  className="min-h-[48px] flex-1 rounded-xl border border-rose-300 bg-rose-50 px-4 text-sm font-semibold text-rose-800 hover:bg-rose-100 sm:flex-initial sm:text-base"
                >
                  ✕ Missed
                </button>
              </div>
            </div>
          ))}
          {(!todayData || todayData.doses.length === 0) && (
            <p className="text-base text-slate-500">No scheduled doses for today yet.</p>
          )}
        </div>
      </section>

      {/* 24x7 Helpline & Family Emergency Strip */}
      <section className="rounded-3xl border border-rose-200 bg-rose-50/70 p-4 sm:p-6">
        <div className="flex items-center gap-2 text-rose-900">
          <PhoneCall className="h-5 w-5 shrink-0" />
          <h2 className="text-lg font-bold">24×7 Emergency & Health Helpline</h2>
        </div>
        <p className="mt-1 text-xs text-rose-800 sm:text-sm">
          Tap any number below for immediate help in an emergency.
        </p>
        <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
          <a
            href="tel:112"
            className="inline-flex min-h-[46px] items-center justify-center gap-1.5 rounded-2xl bg-rose-600 px-3 text-sm font-bold text-white hover:bg-rose-700"
          >
            <PhoneCall className="h-4 w-4" /> 112 Emergency
          </a>
          <a
            href="tel:108"
            className="inline-flex min-h-[46px] items-center justify-center gap-1.5 rounded-2xl bg-white px-3 text-sm font-bold text-rose-900 ring-1 ring-rose-300 hover:bg-rose-100"
          >
            <PhoneCall className="h-4 w-4" /> 108 Ambulance
          </a>
          <a
            href="tel:104"
            className="inline-flex min-h-[46px] items-center justify-center gap-1.5 rounded-2xl bg-white px-3 text-sm font-bold text-slate-900 ring-1 ring-slate-300 hover:bg-slate-100"
          >
            <PhoneCall className="h-4 w-4" /> 104 Healthline
          </a>
          {todayData?.care_profile.emergency_contact && (
            <a
              href={`tel:${todayData.care_profile.emergency_contact}`}
              className="inline-flex min-h-[46px] items-center justify-center gap-1.5 rounded-2xl bg-teal-700 px-3 text-sm font-bold text-white hover:bg-teal-800"
            >
              <PhoneCall className="h-4 w-4" /> Family SOS
            </a>
          )}
        </div>
      </section>
    </div>
  );
}
