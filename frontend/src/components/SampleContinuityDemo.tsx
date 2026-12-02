"use client";

import { useCallback, useEffect, useState } from "react";
import {
  CheckCircle2,
  ClipboardCheck,
  Clock,
  Lock,
  MessageSquarePlus,
  PhoneCall,
  PhoneOff,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Stethoscope,
  Volume2,
} from "lucide-react";
import { speakCareMessage } from "@/lib/careAlerts";

interface DemoTimelineEntry {
  id: string;
  category: string;
  title: string;
  body: string;
  author: string;
  source: string;
  verification_status: string;
  timestamp: string;
}

interface DemoInstructionItem {
  id: string;
  version: number;
  supersedes_id: string | null;
  title: string;
  instruction_text: string;
  diet_notes: string;
  change_summary: string;
  author: string;
  source: string;
  verification_status: string;
  created_at: string;
}

interface DemoInboxItem {
  id: string;
  category: string;
  status: string;
  priority: string;
  owner_name: string;
  expected_response_window: string;
  routing_note: string;
  patient_message: string;
  clinician_reply: string | null;
  reply_verified_by_doctor: boolean;
  created_at: string;
  replied_at: string | null;
}

interface DemoReceptionItem {
  id: string;
  patient_display_name: string;
  category: string;
  status: string;
  priority: string;
  owner_name: string;
  expected_response_window: string;
  routing_note: string;
  clinical_redacted: boolean;
}

interface DemoStatePayload {
  session_id: string;
  namespace: string;
  disclaimer: string;
  flagsmith_independent: boolean;
  clinic: {
    name: string;
    doctor_name: string;
  };
  patient: {
    display_name: string;
    age: number;
    preferred_language: string;
    recent_visit_reason: string;
    last_verified_prescription: {
      reference_code: string;
      doctor_name: string;
      verified_at: string;
      verification_status: string;
      medicines: Array<{
        brand_name: string;
        salts: string[];
        strength: string;
        slot: string;
        timing_instruction: string;
      }>;
    };
  };
  call_state: {
    identity_verified: boolean;
    step: string;
    prompt_hi: string;
    prompt_en: string;
    pending_readback: boolean;
    outcome: string;
    dose_status: string;
    confirmed_recorded_once: boolean;
    transcript_history: Array<{ speaker: string; text: string }>;
  };
  instructions: DemoInstructionItem[];
  inbox: DemoInboxItem[];
  reception_inbox_view: DemoReceptionItem[];
  timeline: DemoTimelineEntry[];
}

export function SampleContinuityDemo() {
  const [demoState, setDemoState] = useState<DemoStatePayload | null>(null);
  const [loading, setLoading] = useState(false);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [identityDigits, setIdentityDigits] = useState("67");
  const [spokenText, setSpokenText] = useState("");
  const [viewMode, setViewMode] = useState<"doctor" | "reception">("doctor");
  const [replyText, setReplyText] = useState(
    "Aaj subah nashte ke 20 minute baad Amlong 5mg le lein. Namak kam rakhein; agar chakkar aaye toh clinic callback slot mein check karein."
  );
  const [dietNoteInput, setDietNoteInput] = useState(
    "Morning light breakfast; low-salt home lunch; avoid pickle/papad."
  );

  const startFreshDemo = useCallback(async () => {
    setLoading(true);
    setErrorMsg(null);
    try {
      const res = await fetch("/api/v1/demo/session", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reset: true }),
      });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || "Could not start sample patient demo.");
      }
      setDemoState(data);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Could not start demo.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void startFreshDemo();
  }, [startFreshDemo]);

  async function runCallStep(
    action: string,
    extra: { utterance?: string; keypad_digit?: string; identity_digits?: string } = {}
  ) {
    if (!demoState) return;
    setBusyAction(action);
    setErrorMsg(null);
    try {
      const res = await fetch("/api/v1/demo/call/step", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          session_id: demoState.session_id,
          action,
          ...extra,
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || "Call step failed.");
      }
      setDemoState(data);
      if (data.call_state?.prompt_hi && action === "replay") {
        speakCareMessage(String(data.call_state.prompt_hi), "hi");
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Call action failed.");
    } finally {
      setBusyAction(null);
    }
  }

  async function handleScheduleCallback(inboxId: string) {
    if (!demoState) return;
    setBusyAction("route");
    setErrorMsg(null);
    try {
      const res = await fetch("/api/v1/demo/clinic/route", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          session_id: demoState.session_id,
          inbox_id: inboxId,
          owner_name: "Dr. Ananya Rao",
          status: "scheduled",
          expected_response_window: "Today 05:00 PM OPD Slot (Not 24/7)",
          routing_note: "Reception scheduled OPD callback slot",
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Routing failed.");
      setDemoState(data);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Routing failed.");
    } finally {
      setBusyAction(null);
    }
  }

  async function handleDoctorReply(inboxId: string) {
    if (!demoState || !replyText.trim()) return;
    setBusyAction("reply");
    setErrorMsg(null);
    try {
      const res = await fetch("/api/v1/demo/clinic/reply", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          session_id: demoState.session_id,
          inbox_id: inboxId,
          reply_text: replyText.trim(),
          create_instruction: true,
          instruction_title: "Updated Morning BP Routine",
          diet_notes: dietNoteInput.trim(),
          change_summary: "Clinician answered callback & updated morning timing/diet note",
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Reply failed.");
      setDemoState(data);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Reply failed.");
    } finally {
      setBusyAction(null);
    }
  }

  const cs = demoState?.call_state;
  const openInbox = demoState?.inbox[0] ?? null;

  return (
    <section
      id="sample-patient-demo"
      className="mb-8 rounded-[32px] border border-teal-200 bg-white p-5 shadow-lg shadow-teal-900/5 sm:p-6"
    >
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 pb-4">
        <div>
          <div className="inline-flex items-center gap-1.5 rounded-full bg-teal-50 px-3 py-1 text-[11px] font-extrabold uppercase tracking-wide text-teal-800 ring-1 ring-teal-200">
            <PhoneCall className="h-3.5 w-3.5" /> Try with a sample patient — No login needed
          </div>
          <h2 className="mt-2 text-xl font-black tracking-tight text-slate-900 sm:text-2xl">
            Post-Visit Care Continuity Walkthrough (Hindi / Hinglish Phone Call → Clinic Inbox → Doctor Reply)
          </h2>
          <p className="mt-1 text-xs text-slate-600 sm:text-sm">
            {demoState?.disclaimer ||
              "Isolated fictional sample patient (Kanta Devi, 67). Zero real patient records, zero provider keys, and completely independent of feature flags."}
          </p>
        </div>

        <button
          type="button"
          onClick={() => void startFreshDemo()}
          disabled={loading}
          className="inline-flex min-h-[38px] items-center gap-1.5 rounded-xl border border-slate-300 bg-slate-50 px-3 text-xs font-bold text-slate-800 hover:bg-slate-100 disabled:opacity-60"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} /> Reset Sample Flow
        </button>
      </div>

      {errorMsg && (
        <div className="mt-3 rounded-2xl border border-rose-200 bg-rose-50 px-4 py-2.5 text-xs font-semibold text-rose-800">
          {errorMsg}
        </div>
      )}

      {!demoState ? (
        <div className="py-10 text-center text-sm font-semibold text-slate-500">
          Preparing isolated sample patient session...
        </div>
      ) : (
        <div className="mt-5 grid gap-5 lg:grid-cols-12">
          {/* LEFT: Step 1 — Older-Adult Friendly Hindi/Hinglish Phone Call Simulator */}
          <div className="space-y-4 rounded-3xl border border-slate-200 bg-slate-50/70 p-4 lg:col-span-5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-extrabold uppercase tracking-wide text-teal-800">
                1. Sample Phone Call (Ordinary Phone UI)
              </span>
              <span
                className={`rounded-full px-2.5 py-0.5 text-[11px] font-bold ${
                  cs?.dose_status === "confirmed_intake"
                    ? "bg-emerald-100 text-emerald-800"
                    : cs?.dose_status === "reported_missed"
                      ? "bg-amber-100 text-amber-800"
                      : "bg-slate-200 text-slate-700"
                }`}
              >
                Status: {cs?.dose_status}
              </span>
            </div>

            <div className="rounded-2xl border border-teal-200 bg-white p-3.5 shadow-2xs">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <p className="text-[11px] font-bold uppercase text-slate-400">
                    {cs?.identity_verified ? "One question at a time (Hinglish)" : "Identity verification gate"}
                  </p>
                  <p className="mt-1 text-sm font-bold leading-snug text-slate-900">
                    {cs?.prompt_hi}
                  </p>
                  <p className="mt-1 text-xs text-slate-600">{cs?.prompt_en}</p>
                </div>
                <button
                  type="button"
                  onClick={() => void runCallStep("replay")}
                  disabled={busyAction !== null}
                  title="Replay question aloud"
                  className="inline-flex shrink-0 items-center gap-1 rounded-xl border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-[11px] font-bold text-slate-700 hover:bg-slate-100"
                >
                  <Volume2 className="h-3.5 w-3.5 text-teal-700" /> Replay
                </button>
              </div>
            </div>

            {!cs?.identity_verified ? (
              <div className="rounded-2xl border border-amber-200 bg-amber-50/70 p-3 space-y-2">
                <p className="text-xs font-semibold text-amber-950">
                  Privacy Gate: Patient age/PIN check happens before any medicine name is spoken on a call.
                </p>
                <div className="flex gap-2">
                  <input
                    type="text"
                    value={identityDigits}
                    onChange={(e) => setIdentityDigits(e.target.value)}
                    aria-label="Fictional verification digits"
                    className="w-28 rounded-xl border border-amber-300 bg-white px-3 py-1.5 text-xs font-bold text-slate-900"
                  />
                  <button
                    type="button"
                    onClick={() => void runCallStep("verify_identity", { identity_digits: identityDigits })}
                    disabled={busyAction !== null}
                    className="rounded-xl bg-teal-700 px-3.5 py-1.5 text-xs font-extrabold text-white hover:bg-teal-800"
                  >
                    Confirm Sample Identity (67)
                  </button>
                </div>
              </div>
            ) : (
              <div className="space-y-3">
                {/* Quick truth-rule Hindi phrase tests */}
                <div className="grid grid-cols-2 gap-2">
                  <button
                    type="button"
                    onClick={() =>
                      void runCallStep("speak", { utterance: "Haan, abhi leni hai" })
                    }
                    disabled={busyAction !== null}
                    className="rounded-xl border border-amber-300 bg-amber-50 px-2.5 py-2 text-left text-xs font-bold text-amber-900 hover:bg-amber-100"
                  >
                    &ldquo;Haan, abhi leni hai&rdquo;
                    <span className="block text-[10px] font-medium text-amber-700">
                      Stays pending (NOT taken)
                    </span>
                  </button>

                  <button
                    type="button"
                    onClick={() =>
                      void runCallStep("speak", { utterance: "Haan Amlong 5mg le li" })
                    }
                    disabled={busyAction !== null}
                    className="rounded-xl border border-teal-300 bg-teal-50 px-2.5 py-2 text-left text-xs font-bold text-teal-900 hover:bg-teal-100"
                  >
                    &ldquo;Haan Amlong 5mg le li&rdquo;
                    <span className="block text-[10px] font-medium text-teal-700">
                      Triggers read-back check
                    </span>
                  </button>
                </div>

                {cs?.pending_readback && (
                  <button
                    type="button"
                    onClick={() => void runCallStep("confirm_readback")}
                    disabled={busyAction !== null}
                    className="flex w-full items-center justify-center gap-1.5 rounded-xl bg-emerald-700 px-3 py-2.5 text-xs font-extrabold text-white shadow-xs hover:bg-emerald-800"
                  >
                    <CheckCircle2 className="h-4 w-4" /> Confirm Read-Back (Haan, Pakka Le Li)
                  </button>
                )}

                {/* Keypad Fallback (Ordinary Feature Phone) */}
                <div>
                  <p className="mb-1.5 text-[11px] font-bold uppercase text-slate-500">
                    Ordinary Phone Keypad Fallback
                  </p>
                  <div className="grid grid-cols-4 gap-1.5">
                    <button
                      type="button"
                      onClick={() => void runCallStep("keypad", { keypad_digit: "1" })}
                      className="rounded-xl border border-slate-200 bg-white py-2 text-xs font-extrabold text-slate-800 hover:bg-slate-100"
                    >
                      1 Taken
                    </button>
                    <button
                      type="button"
                      onClick={() => void runCallStep("keypad", { keypad_digit: "2" })}
                      className="rounded-xl border border-slate-200 bg-white py-2 text-xs font-extrabold text-slate-800 hover:bg-slate-100"
                    >
                      2 Soon
                    </button>
                    <button
                      type="button"
                      onClick={() => void runCallStep("keypad", { keypad_digit: "3" })}
                      className="rounded-xl border border-slate-200 bg-white py-2 text-xs font-extrabold text-slate-800 hover:bg-slate-100"
                    >
                      3 Missed
                    </button>
                    <button
                      type="button"
                      onClick={() => void runCallStep("keypad", { keypad_digit: "9" })}
                      className="rounded-xl border border-rose-200 bg-rose-50 py-2 text-xs font-extrabold text-rose-800 hover:bg-rose-100"
                    >
                      9 Callback
                    </button>
                  </div>
                </div>

                {/* Custom Hinglish utterance + Silence / Disconnect */}
                <div className="flex gap-2">
                  <input
                    type="text"
                    value={spokenText}
                    onChange={(e) => setSpokenText(e.target.value)}
                    placeholder="Type Hinglish answer or question..."
                    className="min-w-0 flex-1 rounded-xl border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-900"
                  />
                  <button
                    type="button"
                    onClick={() => {
                      if (spokenText.trim()) {
                        void runCallStep("speak", { utterance: spokenText.trim() });
                        setSpokenText("");
                      }
                    }}
                    className="rounded-xl bg-slate-800 px-3 py-1.5 text-xs font-bold text-white hover:bg-slate-900"
                  >
                    Send
                  </button>
                </div>

                <div className="flex gap-2 text-[11px]">
                  <button
                    type="button"
                    onClick={() => void runCallStep("silence")}
                    className="flex-1 rounded-xl border border-slate-200 bg-white px-2.5 py-1.5 font-bold text-slate-600 hover:bg-slate-100"
                  >
                    Simulate Silence
                  </button>
                  <button
                    type="button"
                    onClick={() => void runCallStep("disconnect")}
                    className="inline-flex flex-1 items-center justify-center gap-1 rounded-xl border border-slate-200 bg-white px-2.5 py-1.5 font-bold text-slate-600 hover:bg-slate-100"
                  >
                    <PhoneOff className="h-3 w-3" /> Disconnect
                  </button>
                </div>
              </div>
            )}

            {/* Boundary & Transcript log */}
            <div className="rounded-2xl border border-slate-200 bg-white p-3">
              <p className="text-[11px] font-bold uppercase text-slate-400">
                Minimal Call Log (No AI treatment changes)
              </p>
              <ul className="mt-1.5 max-h-32 space-y-1 overflow-y-auto text-xs">
                {cs?.transcript_history.map((entry, idx) => (
                  <li key={idx} className="text-slate-700">
                    <span className="font-bold text-slate-900">
                      {entry.speaker === "system" ? "Call:" : "Patient:"}
                    </span>{" "}
                    {entry.text}
                  </li>
                ))}
              </ul>
            </div>
          </div>

          {/* RIGHT: Step 2 & 3 — Doctor vs Reception View + Inbox Reply + Timeline */}
          <div className="space-y-4 lg:col-span-7">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="inline-flex rounded-xl border border-slate-200 bg-slate-100 p-1">
                <button
                  type="button"
                  onClick={() => setViewMode("doctor")}
                  className={`inline-flex items-center gap-1 rounded-lg px-3 py-1.5 text-xs font-extrabold transition ${
                    viewMode === "doctor"
                      ? "bg-white text-teal-900 shadow-2xs"
                      : "text-slate-600 hover:text-slate-900"
                  }`}
                >
                  <Stethoscope className="h-3.5 w-3.5" /> Doctor View (Full Continuity)
                </button>
                <button
                  type="button"
                  onClick={() => setViewMode("reception")}
                  className={`inline-flex items-center gap-1 rounded-lg px-3 py-1.5 text-xs font-extrabold transition ${
                    viewMode === "reception"
                      ? "bg-white text-amber-900 shadow-2xs"
                      : "text-slate-600 hover:text-slate-900"
                  }`}
                >
                  <Lock className="h-3.5 w-3.5" /> Reception View (Clinical Redacted)
                </button>
              </div>

              <span className="text-[11px] font-semibold text-slate-500">
                {demoState.clinic.name} • {demoState.patient.display_name}, {demoState.patient.age}
              </span>
            </div>

            {viewMode === "reception" ? (
              <div className="rounded-3xl border border-amber-200 bg-amber-50/50 p-4 space-y-3">
                <div className="flex items-center gap-2 text-xs font-extrabold text-amber-950">
                  <ShieldAlert className="h-4 w-4 text-amber-700" />
                  Least-Privilege Reception Queue: routing &amp; callback windows only (clinical notes &amp; prescriptions hidden)
                </div>
                {demoState.reception_inbox_view.map((item) => (
                  <div key={item.id} className="rounded-2xl border border-amber-200 bg-white p-3.5 text-xs space-y-1.5">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-extrabold text-slate-900">
                        {item.patient_display_name} — {item.category}
                      </span>
                      <span className="rounded-full bg-amber-100 px-2.5 py-0.5 text-[11px] font-bold text-amber-900">
                        {item.status} • {item.priority}
                      </span>
                    </div>
                    <p className="text-slate-700">
                      <strong>Owner:</strong> {item.owner_name} • <strong>Window:</strong> {item.expected_response_window}
                    </p>
                    <p className="text-slate-500">
                      Clinical Content: <span className="font-bold">[Redacted for Reception Role]</span>
                    </p>
                    <button
                      type="button"
                      onClick={() => void handleScheduleCallback(item.id)}
                      disabled={busyAction !== null}
                      className="mt-1 inline-flex items-center gap-1 rounded-xl bg-amber-700 px-3 py-1.5 text-[11px] font-bold text-white hover:bg-amber-800"
                    >
                      <Clock className="h-3 w-3" /> Assign &amp; Confirm OPD Callback Slot
                    </button>
                  </div>
                ))}
              </div>
            ) : (
              <div className="space-y-4">
                {/* 30-Second Patient Summary + Versioned Instructions */}
                <div className="grid gap-3 sm:grid-cols-2">
                  <div className="rounded-2xl border border-slate-200 bg-slate-50 p-3.5 text-xs">
                    <p className="text-[11px] font-extrabold uppercase text-teal-800">
                      2. Last Verified Prescription
                    </p>
                    <p className="mt-1 font-bold text-slate-900">
                      {demoState.patient.last_verified_prescription.reference_code} •{" "}
                      {demoState.patient.last_verified_prescription.doctor_name}
                    </p>
                    <ul className="mt-1.5 space-y-1">
                      {demoState.patient.last_verified_prescription.medicines.map((med) => (
                        <li key={med.brand_name} className="rounded-lg bg-white p-2 border border-slate-100">
                          <span className="font-bold text-slate-900">
                            {med.brand_name} ({med.strength})
                          </span>
                          <span className="block text-[11px] text-slate-600">
                            {med.slot} • {med.timing_instruction}
                          </span>
                        </li>
                      ))}
                    </ul>
                  </div>

                  <div className="rounded-2xl border border-slate-200 bg-slate-50 p-3.5 text-xs">
                    <p className="text-[11px] font-extrabold uppercase text-teal-800">
                      Versioned Clinician Instructions ({demoState.instructions.length})
                    </p>
                    <div className="mt-1.5 max-h-36 space-y-1.5 overflow-y-auto">
                      {demoState.instructions.map((inst) => (
                        <div key={inst.id} className="rounded-lg border border-slate-200 bg-white p-2">
                          <div className="flex items-center justify-between gap-1">
                            <span className="font-bold text-slate-900">
                              v{inst.version}: {inst.title}
                            </span>
                            <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-bold text-emerald-700">
                              {inst.verification_status}
                            </span>
                          </div>
                          <p className="mt-0.5 text-[11px] text-slate-700">{inst.instruction_text}</p>
                          {inst.diet_notes && (
                            <p className="mt-0.5 text-[11px] font-medium text-teal-800">
                              Diet: {inst.diet_notes}
                            </p>
                          )}
                        </div>
                      ))}
                    </div>
                  </div>
                </div>

                {/* Clinic Inbox + Doctor Approved Reply */}
                {openInbox && (
                  <div className="rounded-2xl border border-teal-200 bg-teal-50/40 p-4 text-xs space-y-2.5">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="inline-flex items-center gap-1 font-extrabold text-teal-950">
                        <MessageSquarePlus className="h-4 w-4 text-teal-700" />
                        3. Clinic Inbox ({openInbox.category} • {openInbox.status})
                      </span>
                      <span className="text-[11px] font-semibold text-slate-600">
                        Owner: {openInbox.owner_name} • {openInbox.expected_response_window}
                      </span>
                    </div>

                    <div className="rounded-xl bg-white p-3 border border-teal-100">
                      <p className="font-bold text-slate-900">Patient / Call Triggered Note:</p>
                      <p className="mt-0.5 text-slate-700">{openInbox.patient_message}</p>
                      {openInbox.clinician_reply && (
                        <div className="mt-2 rounded-lg bg-emerald-50 border border-emerald-200 p-2">
                          <p className="font-extrabold text-emerald-900 flex items-center gap-1">
                            <ShieldCheck className="h-3.5 w-3.5" /> Clinician-Approved Reply:
                          </p>
                          <p className="mt-0.5 text-emerald-950">{openInbox.clinician_reply}</p>
                        </div>
                      )}
                    </div>

                    <div className="grid gap-2 sm:grid-cols-2">
                      <textarea
                        rows={2}
                        value={replyText}
                        onChange={(e) => setReplyText(e.target.value)}
                        aria-label="Doctor approved reply"
                        className="rounded-xl border border-slate-300 bg-white p-2 text-xs text-slate-900"
                      />
                      <textarea
                        rows={2}
                        value={dietNoteInput}
                        onChange={(e) => setDietNoteInput(e.target.value)}
                        aria-label="Diet note"
                        className="rounded-xl border border-slate-300 bg-white p-2 text-xs text-slate-900"
                      />
                    </div>
                    <div className="flex flex-wrap gap-2">
                      <button
                        type="button"
                        onClick={() => void handleScheduleCallback(openInbox.id)}
                        disabled={busyAction !== null}
                        className="inline-flex items-center gap-1 rounded-xl border border-slate-300 bg-white px-3 py-1.5 font-bold text-slate-800 hover:bg-slate-50"
                      >
                        <Clock className="h-3.5 w-3.5" /> Schedule Callback
                      </button>
                      <button
                        type="button"
                        onClick={() => void handleDoctorReply(openInbox.id)}
                        disabled={busyAction !== null}
                        className="inline-flex items-center gap-1 rounded-xl bg-teal-700 px-3.5 py-1.5 font-extrabold text-white hover:bg-teal-800"
                      >
                        <ClipboardCheck className="h-3.5 w-3.5" /> Send Doctor Reply &amp; Save v2 Instruction
                      </button>
                    </div>
                  </div>
                )}

                {/* Doctor Timeline with Author / Source / Timestamp / Verification */}
                <div className="rounded-2xl border border-slate-200 bg-white p-3.5 text-xs">
                  <p className="text-[11px] font-extrabold uppercase text-slate-500">
                    Patient Timeline (Author, Source, Time &amp; Verification Preserved)
                  </p>
                  <div className="mt-2 max-h-44 space-y-2 overflow-y-auto">
                    {demoState.timeline.map((item) => (
                      <div key={item.id} className="rounded-xl border border-slate-100 bg-slate-50 p-2.5">
                        <div className="flex flex-wrap items-center justify-between gap-1">
                          <span className="font-bold text-slate-900">{item.title}</span>
                          <span className="rounded-full bg-white px-2 py-0.5 text-[10px] font-bold text-slate-700 border border-slate-200">
                            {item.verification_status} • {item.source}
                          </span>
                        </div>
                        <p className="mt-0.5 text-slate-700">{item.body}</p>
                        <p className="mt-1 text-[10px] text-slate-500">
                          Author: {item.author} • {new Date(item.timestamp).toLocaleString()}
                        </p>
                      </div>
                    ))}
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>
      )}
    </section>
  );
}
