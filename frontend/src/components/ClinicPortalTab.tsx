"use client";

import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  CalendarClock,
  CheckCircle2,
  ClipboardList,
  Lock,
  MessageSquarePlus,
  PhoneCall,
  RefreshCw,
  Search,
  Send,
  ShieldCheck,
  Stethoscope,
} from "lucide-react";

interface ClinicDashboardResponse {
  clinic: { id: string; slug: string; name: string; phone: string };
  actor_role: "doctor" | "staff" | "reception" | string;
  care_boundary_notice: string;
  patients: Array<{
    care_profile_id: string;
    display_name: string;
    age: number | null;
    visit_reason: string;
    recent_visit_at: string;
    open_inbox_count: number;
    unacknowledged_alerts: number;
    needs_attention: boolean;
  }>;
  prioritized_queue: Array<{
    id: string;
    care_profile_id: string;
    patient_display_name: string;
    category: string;
    status: string;
    priority: string;
    owner_user_id: string | null;
    expected_response_window: string;
    routing_note: string;
    clinical_redacted: boolean;
    subject: string | null;
    patient_message: string | null;
    clinician_reply: string | null;
    reply_verified_by_doctor: boolean;
  }>;
}

interface ClinicPatientDetail {
  clinic: { id: string; name: string };
  actor_role: string;
  care_boundary_notice: string;
  summary_30s: {
    care_profile_id: string;
    display_name: string;
    age: number | null;
    visit_reason: string;
    recent_visit_at: string;
    conditions: string[];
    open_questions_count: number;
    active_alerts_count: number;
    last_verified_rx_code: string | null;
    latest_instruction_title: string | null;
    latest_diet_notes: string;
  };
  last_verified_prescription: {
    id: string;
    reference_code: string;
    doctor_name: string;
    clinic_name: string;
    prescribed_date: string;
    verification_status: string;
    verified_at: string | null;
    regimens: Array<{
      id: string;
      brand_name: string;
      salts: string[];
      strength: string;
      schedule_slots: string[];
      timing_instruction: string;
      course_type: string;
    }>;
  } | null;
  instructions: Array<{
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
  }>;
  timeline: Array<{
    id: string;
    entry_type: string;
    title: string;
    body: string;
    clinician_reply?: string | null;
    author: string;
    source: string;
    verification_status: string;
    timestamp: string;
  }>;
}

interface PatientQuestionItem {
  id: string;
  category: string;
  status: string;
  priority: string;
  subject: string;
  message: string;
  expected_response_window: string;
  clinician_reply: string | null;
  reply_verified_by_doctor: boolean;
  created_at: string;
}

export function ClinicPortalTab({
  selectedProfileId,
  authToken,
}: {
  selectedProfileId: string;
  authToken: string | null;
}) {
  const [dashboard, setDashboard] = useState<ClinicDashboardResponse | null>(null);
  const [selectedPatientId, setSelectedPatientId] = useState<string>("");
  const [patientDetail, setPatientDetail] = useState<ClinicPatientDetail | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [noClinicAccess, setNoClinicAccess] = useState(false);
  const [loading, setLoading] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [noticeMsg, setNoticeMsg] = useState<string | null>(null);

  // Doctor instruction & reply controls
  const [instTitle, setInstTitle] = useState("");
  const [instBody, setInstBody] = useState("");
  const [instDiet, setInstDiet] = useState("");
  const [instSummary, setInstSummary] = useState("");
  const [activeInboxId, setActiveInboxId] = useState<string | null>(null);
  const [replyText, setReplyText] = useState("");

  // Patient-side clinic question thread state
  const [patientQuestions, setPatientQuestions] = useState<PatientQuestionItem[]>([]);
  const [qClinicId, setQClinicId] = useState("");
  const [qSubject, setQSubject] = useState("");
  const [qMessage, setQMessage] = useState("");
  const [qCategory, setQCategory] = useState<"question" | "callback">("question");

  const authHeaders = useCallback((): Record<string, string> => {
    const token =
      authToken ||
      (typeof window !== "undefined" ? window.localStorage.getItem("carerakho_token") : null);
    const headers: Record<string, string> = { "Content-Type": "application/json" };
    if (token) headers.Authorization = `Bearer ${token}`;
    return headers;
  }, [authToken]);

  const loadDashboard = useCallback(
    async (q = searchQuery) => {
      setLoading(true);
      setErrorMsg(null);
      try {
        const params = new URLSearchParams();
        if (q.trim()) params.set("q", q.trim());
        const res = await fetch(`/api/v1/clinic/dashboard?${params.toString()}`, {
          headers: authHeaders(),
          cache: "no-store",
        });
        if (res.status === 403) {
          setNoClinicAccess(true);
          setDashboard(null);
          return;
        }
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Could not load clinic dashboard.");
        setNoClinicAccess(false);
        setDashboard(data);
        if (!selectedPatientId && data.patients?.length > 0) {
          setSelectedPatientId(data.patients[0].care_profile_id);
        }
      } catch (err) {
        setErrorMsg(err instanceof Error ? err.message : "Clinic load failed.");
      } finally {
        setLoading(false);
      }
    },
    [authHeaders, searchQuery, selectedPatientId]
  );

  const loadPatientDetail = useCallback(
    async (profileId: string, clinicId?: string) => {
      if (!profileId || dashboard?.actor_role === "reception") {
        setPatientDetail(null);
        return;
      }
      try {
        const qs = clinicId ? `?clinic_id=${encodeURIComponent(clinicId)}` : "";
        const res = await fetch(`/api/v1/clinic/patients/${profileId}${qs}`, {
          headers: authHeaders(),
          cache: "no-store",
        });
        if (res.status === 403) {
          setPatientDetail(null);
          return;
        }
        const data = await res.json();
        if (res.ok) setPatientDetail(data);
      } catch {
        // Handled smoothly without exposing stack traces
      }
    },
    [authHeaders, dashboard?.actor_role]
  );

  const loadPatientQuestions = useCallback(async () => {
    if (!selectedProfileId) return;
    try {
      const res = await fetch(`/api/v1/clinic/patient-questions/${selectedProfileId}`, {
        headers: authHeaders(),
        cache: "no-store",
      });
      if (res.ok) {
        const data = await res.json();
        setPatientQuestions(data.items || []);
      }
    } catch {
      // Ignore if not linked
    }
  }, [authHeaders, selectedProfileId]);

  useEffect(() => {
    void loadDashboard("");
    void loadPatientQuestions();
  }, [loadDashboard, loadPatientQuestions]);

  useEffect(() => {
    if (selectedPatientId && dashboard && dashboard.actor_role !== "reception") {
      void loadPatientDetail(selectedPatientId, dashboard.clinic.id);
    }
  }, [selectedPatientId, dashboard, loadPatientDetail]);

  async function handleSaveVersionedInstruction(e: React.FormEvent) {
    e.preventDefault();
    if (!selectedPatientId || !dashboard) return;
    setErrorMsg(null);
    setNoticeMsg(null);
    try {
      const res = await fetch(`/api/v1/clinic/patients/${selectedPatientId}/instructions`, {
        method: "POST",
        headers: authHeaders(),
        body: JSON.stringify({
          clinic_id: dashboard.clinic.id,
          title: instTitle.trim(),
          instruction_text: instBody.trim(),
          diet_notes: instDiet.trim(),
          change_summary: instSummary.trim() || "Doctor versioned update",
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Failed to save instruction.");
      setInstTitle("");
      setInstBody("");
      setInstDiet("");
      setInstSummary("");
      setNoticeMsg(`Saved clinician-approved instruction v${data.version}. Previous versions preserved.`);
      await loadPatientDetail(selectedPatientId, dashboard.clinic.id);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Could not save instruction.");
    }
  }

  async function handleRouteInboxItem(itemId: string, nextStatus: "scheduled" | "closed") {
    setErrorMsg(null);
    setNoticeMsg(null);
    try {
      const res = await fetch(`/api/v1/clinic/inbox/${itemId}/route`, {
        method: "POST",
        headers: authHeaders(),
        body: JSON.stringify({
          status: nextStatus,
          expected_response_window: "Next OPD slot / within 1 working day (Not 24/7)",
          routing_note: nextStatus === "scheduled" ? "Callback scheduled by clinic desk" : "Closed after handling",
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Routing failed.");
      setNoticeMsg(`Inbox item updated to ${data.status}.`);
      await loadDashboard();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Routing failed.");
    }
  }

  async function handleSendDoctorReply(itemId: string) {
    if (!replyText.trim()) return;
    setErrorMsg(null);
    setNoticeMsg(null);
    try {
      const res = await fetch(`/api/v1/clinic/inbox/${itemId}/reply`, {
        method: "POST",
        headers: authHeaders(),
        body: JSON.stringify({
          reply_text: replyText.trim(),
          close_item: true,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Reply failed.");
      setReplyText("");
      setActiveInboxId(null);
      setNoticeMsg("Clinician-approved reply posted.");
      await loadDashboard();
      if (selectedPatientId && dashboard) {
        await loadPatientDetail(selectedPatientId, dashboard.clinic.id);
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Reply failed.");
    }
  }

  async function handleSubmitPatientQuestion(e: React.FormEvent) {
    e.preventDefault();
    if (!selectedProfileId || !qClinicId.trim() || !qMessage.trim()) return;
    setErrorMsg(null);
    setNoticeMsg(null);
    try {
      const res = await fetch("/api/v1/clinic/patient-questions", {
        method: "POST",
        headers: authHeaders(),
        body: JSON.stringify({
          clinic_id: qClinicId.trim(),
          care_profile_id: selectedProfileId,
          category: qCategory,
          subject: qSubject.trim() || "Follow-up question",
          message: qMessage.trim(),
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Could not submit question.");
      setQSubject("");
      setQMessage("");
      setNoticeMsg(data.notice || "Question added to clinic inbox.");
      await loadPatientQuestions();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Question submission failed.");
    }
  }

  return (
    <div className="space-y-5">
      {errorMsg && (
        <div className="rounded-2xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs font-bold text-rose-800">
          {errorMsg}
        </div>
      )}
      {noticeMsg && (
        <div className="rounded-2xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-xs font-bold text-emerald-800">
          {noticeMsg}
        </div>
      )}

      {dashboard ? (
        <section className="rounded-3xl border border-slate-200 bg-white p-5 shadow-xs space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-3">
            <div>
              <span className="inline-flex items-center gap-1 rounded-full bg-teal-50 px-3 py-1 text-[11px] font-extrabold text-teal-800">
                <Stethoscope className="h-3.5 w-3.5" /> {dashboard.clinic.name} • Role: {dashboard.actor_role}
              </span>
              <h3 className="mt-1.5 text-lg font-black text-slate-900">
                Clinic Continuity Workspace
              </h3>
              <p className="text-xs text-slate-600">{dashboard.care_boundary_notice}</p>
            </div>
            <div className="flex items-center gap-2">
              <div className="relative">
                <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-slate-400" />
                <input
                  type="text"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Search assigned patients..."
                  className="rounded-xl border border-slate-300 bg-white pl-8 pr-3 py-1.5 text-xs text-slate-900"
                />
              </div>
              <button
                type="button"
                onClick={() => void loadDashboard(searchQuery)}
                disabled={loading}
                className="inline-flex items-center gap-1 rounded-xl border border-slate-300 bg-slate-50 px-3 py-1.5 text-xs font-bold text-slate-800 hover:bg-slate-100"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} /> Refresh
              </button>
            </div>
          </div>

          <div className="grid gap-4 lg:grid-cols-12">
            {/* Assigned Patients + Prioritized Queue */}
            <div className="space-y-4 lg:col-span-5">
              <div className="rounded-2xl border border-slate-200 bg-slate-50 p-3.5">
                <p className="text-[11px] font-extrabold uppercase text-slate-500">
                  Prioritized Queue ({dashboard.prioritized_queue.length})
                </p>
                <div className="mt-2 space-y-2 max-h-60 overflow-y-auto">
                  {dashboard.prioritized_queue.length === 0 ? (
                    <p className="text-xs text-slate-500">No open inbox or callback items.</p>
                  ) : (
                    dashboard.prioritized_queue.map((item) => (
                      <div key={item.id} className="rounded-xl border border-slate-200 bg-white p-2.5 text-xs space-y-1.5">
                        <div className="flex items-center justify-between gap-1">
                          <span className="font-bold text-slate-900">
                            {item.patient_display_name} • {item.category}
                          </span>
                          <span className="rounded-full bg-amber-50 px-2 py-0.5 text-[10px] font-bold text-amber-800">
                            {item.priority} / {item.status}
                          </span>
                        </div>
                        {item.clinical_redacted ? (
                          <p className="inline-flex items-center gap-1 text-[11px] font-semibold text-amber-800">
                            <Lock className="h-3 w-3" /> Clinical details redacted for reception role
                          </p>
                        ) : (
                          <>
                            <p className="font-semibold text-slate-800">{item.subject}</p>
                            <p className="text-slate-600">{item.patient_message}</p>
                            {item.clinician_reply && (
                              <p className="rounded-lg bg-emerald-50 p-1.5 text-[11px] text-emerald-900">
                                Reply: {item.clinician_reply}
                              </p>
                            )}
                          </>
                        )}
                        <p className="text-[10px] text-slate-500">
                          Window: {item.expected_response_window}
                        </p>
                        <div className="flex flex-wrap gap-1.5">
                          <button
                            type="button"
                            onClick={() => void handleRouteInboxItem(item.id, "scheduled")}
                            className="rounded-lg border border-slate-200 bg-slate-50 px-2 py-1 text-[11px] font-bold text-slate-700 hover:bg-slate-100"
                          >
                            <CalendarClock className="inline h-3 w-3 mr-1" /> Schedule Callback
                          </button>
                          {dashboard.actor_role === "doctor" && (
                            <button
                              type="button"
                              onClick={() => setActiveInboxId(item.id === activeInboxId ? null : item.id)}
                              className="rounded-lg bg-teal-700 px-2.5 py-1 text-[11px] font-bold text-white hover:bg-teal-800"
                            >
                              Reply as Doctor
                            </button>
                          )}
                        </div>
                        {activeInboxId === item.id && (
                          <div className="mt-2 space-y-1.5 border-t border-slate-100 pt-2">
                            <textarea
                              rows={2}
                              value={replyText}
                              onChange={(e) => setReplyText(e.target.value)}
                              placeholder="Enter clinician-approved reply..."
                              className="w-full rounded-lg border border-slate-300 p-2 text-xs text-slate-900"
                            />
                            <button
                              type="button"
                              onClick={() => void handleSendDoctorReply(item.id)}
                              className="inline-flex items-center gap-1 rounded-lg bg-emerald-700 px-3 py-1 text-[11px] font-bold text-white"
                            >
                              <Send className="h-3 w-3" /> Send Approved Reply
                            </button>
                          </div>
                        )}
                      </div>
                    ))
                  )}
                </div>
              </div>

              <div className="rounded-2xl border border-slate-200 bg-slate-50 p-3.5">
                <p className="text-[11px] font-extrabold uppercase text-slate-500">
                  Assigned Patients ({dashboard.patients.length})
                </p>
                <div className="mt-2 space-y-1.5">
                  {dashboard.patients.map((pt) => (
                    <button
                      key={pt.care_profile_id}
                      type="button"
                      onClick={() => setSelectedPatientId(pt.care_profile_id)}
                      className={`w-full rounded-xl border p-2.5 text-left text-xs transition ${
                        selectedPatientId === pt.care_profile_id
                          ? "border-teal-500 bg-teal-50"
                          : "border-slate-200 bg-white hover:bg-slate-50"
                      }`}
                    >
                      <div className="flex items-center justify-between">
                        <span className="font-bold text-slate-900">
                          {pt.display_name} {pt.age ? `(${pt.age})` : ""}
                        </span>
                        {pt.needs_attention && (
                          <span className="rounded-full bg-rose-100 px-2 py-0.5 text-[10px] font-bold text-rose-800">
                            Needs Attention
                          </span>
                        )}
                      </div>
                      <p className="mt-0.5 text-[11px] text-slate-600">{pt.visit_reason}</p>
                    </button>
                  ))}
                </div>
              </div>
            </div>

            {/* 30-Second Doctor Patient Summary & Versioned Instructions */}
            <div className="lg:col-span-7">
              {dashboard.actor_role === "reception" ? (
                <div className="rounded-2xl border border-amber-200 bg-amber-50 p-6 text-xs text-amber-950">
                  <p className="font-extrabold flex items-center gap-1.5">
                    <Lock className="h-4 w-4 text-amber-700" /> Clinical Record View Restricted
                  </p>
                  <p className="mt-1">
                    Reception accounts have access to minimum routing and callback scheduling in the queue on the left. Clinical timelines, prescriptions, and doctor notes are restricted to doctors and clinical staff.
                  </p>
                </div>
              ) : patientDetail ? (
                <div className="space-y-4 rounded-2xl border border-slate-200 bg-white p-4">
                  <div className="border-b border-slate-100 pb-3">
                    <h4 className="text-base font-black text-slate-900">
                      30-Second Patient Summary — {patientDetail.summary_30s.display_name}
                    </h4>
                    <p className="text-xs text-slate-600">
                      Recent Visit: {patientDetail.summary_30s.visit_reason} • Open Questions:{" "}
                      {patientDetail.summary_30s.open_questions_count} • Active Alerts:{" "}
                      {patientDetail.summary_30s.active_alerts_count}
                    </p>
                  </div>

                  {patientDetail.last_verified_prescription && (
                    <div className="rounded-2xl bg-slate-50 border border-slate-200 p-3 text-xs">
                      <p className="font-extrabold text-teal-900">
                        Last Clinician-Verified Prescription ({patientDetail.last_verified_prescription.reference_code})
                      </p>
                      <p className="text-[11px] text-slate-600">
                        {patientDetail.last_verified_prescription.doctor_name} • Status:{" "}
                        {patientDetail.last_verified_prescription.verification_status}
                      </p>
                      <div className="mt-2 grid gap-1.5 sm:grid-cols-2">
                        {patientDetail.last_verified_prescription.regimens.map((reg) => (
                          <div key={reg.id} className="rounded-lg bg-white border border-slate-100 p-2">
                            <span className="font-bold text-slate-900">
                              {reg.brand_name} ({reg.strength})
                            </span>
                            <span className="block text-[11px] text-slate-600">
                              {reg.schedule_slots.join(", ")} • {reg.timing_instruction}
                            </span>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  {dashboard.actor_role === "doctor" && (
                    <form
                      onSubmit={(e) => void handleSaveVersionedInstruction(e)}
                      className="rounded-2xl border border-teal-200 bg-teal-50/40 p-3 text-xs space-y-2"
                    >
                      <p className="font-extrabold text-teal-950">
                        Append Versioned Clinician Instruction (Never overwrites earlier versions)
                      </p>
                      <div className="grid gap-2 sm:grid-cols-2">
                        <input
                          type="text"
                          required
                          value={instTitle}
                          onChange={(e) => setInstTitle(e.target.value)}
                          placeholder="Instruction title (e.g. Updated Diet & Walk)"
                          className="rounded-xl border border-slate-300 bg-white px-2.5 py-1.5"
                        />
                        <input
                          type="text"
                          value={instSummary}
                          onChange={(e) => setInstSummary(e.target.value)}
                          placeholder="What changed?"
                          className="rounded-xl border border-slate-300 bg-white px-2.5 py-1.5"
                        />
                      </div>
                      <textarea
                        rows={2}
                        required
                        value={instBody}
                        onChange={(e) => setInstBody(e.target.value)}
                        placeholder="Clinician-approved post-visit instruction..."
                        className="w-full rounded-xl border border-slate-300 bg-white p-2"
                      />
                      <input
                        type="text"
                        value={instDiet}
                        onChange={(e) => setInstDiet(e.target.value)}
                        placeholder="Optional clinician diet notes..."
                        className="w-full rounded-xl border border-slate-300 bg-white px-2.5 py-1.5"
                      />
                      <button
                        type="submit"
                        className="inline-flex items-center gap-1 rounded-xl bg-teal-700 px-3 py-1.5 font-extrabold text-white hover:bg-teal-800"
                      >
                        <CheckCircle2 className="h-3.5 w-3.5" /> Save Approved Version
                      </button>
                    </form>
                  )}

                  <div className="space-y-2 text-xs">
                    <p className="font-extrabold uppercase text-slate-500">
                      Doctor Timeline &amp; Version History ({patientDetail.timeline.length})
                    </p>
                    <div className="max-h-60 space-y-2 overflow-y-auto">
                      {patientDetail.timeline.map((item) => (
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
              ) : (
                <div className="rounded-2xl border border-slate-200 bg-slate-50 p-6 text-xs text-slate-500">
                  Select an assigned patient to view their 30-second continuity timeline.
                </div>
              )}
            </div>
          </div>
        </section>
      ) : noClinicAccess ? (
        <section className="rounded-3xl border border-slate-200 bg-white p-5 shadow-xs space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <span className="inline-flex items-center gap-1 rounded-full bg-teal-50 px-3 py-1 text-[11px] font-extrabold text-teal-800">
                <ShieldCheck className="h-3.5 w-3.5" /> Patient &amp; Caregiver Post-Visit Clinic Desk
              </span>
              <h3 className="mt-1.5 text-lg font-black text-slate-900">
                Ask Your Assigned Clinic or Track Follow-up Questions
              </h3>
              <p className="text-xs text-slate-600">
                Your account is signed in as a family/patient account. Questions never alter your prescription automatically and are answered during clinic hours (not 24/7 monitoring).
              </p>
            </div>
          </div>

          <form onSubmit={(e) => void handleSubmitPatientQuestion(e)} className="grid gap-3 rounded-2xl bg-slate-50 border border-slate-200 p-4 text-xs sm:grid-cols-2">
            <input
              type="text"
              required
              value={qClinicId}
              onChange={(e) => setQClinicId(e.target.value)}
              placeholder="Clinic ID (assigned by your clinic)"
              className="rounded-xl border border-slate-300 bg-white px-3 py-2"
            />
            <select
              value={qCategory}
              onChange={(e) => setQCategory(e.target.value === "callback" ? "callback" : "question")}
              className="rounded-xl border border-slate-300 bg-white px-3 py-2"
            >
              <option value="question">Question about existing instruction</option>
              <option value="callback">Request clinician callback</option>
            </select>
            <input
              type="text"
              value={qSubject}
              onChange={(e) => setQSubject(e.target.value)}
              placeholder="Short subject (e.g. Dawai aur nashta timing)"
              className="rounded-xl border border-slate-300 bg-white px-3 py-2 sm:col-span-2"
            />
            <textarea
              rows={2}
              required
              value={qMessage}
              onChange={(e) => setQMessage(e.target.value)}
              placeholder="Write your question clearly..."
              className="rounded-xl border border-slate-300 bg-white p-2 sm:col-span-2"
            />
            <button
              type="submit"
              className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-teal-700 px-4 py-2 font-extrabold text-white hover:bg-teal-800 sm:w-fit"
            >
              <MessageSquarePlus className="h-4 w-4" /> Send to Clinic Inbox
            </button>
          </form>

          {patientQuestions.length > 0 && (
            <div className="space-y-2 text-xs">
              <p className="font-extrabold uppercase text-slate-500">Submitted Questions</p>
              {patientQuestions.map((q) => (
                <div key={q.id} className="rounded-2xl border border-slate-200 bg-slate-50 p-3">
                  <div className="flex items-center justify-between">
                    <span className="font-bold text-slate-900">{q.subject}</span>
                    <span className="rounded-full bg-white px-2 py-0.5 text-[10px] font-bold text-slate-700 border border-slate-200">
                      {q.status}
                    </span>
                  </div>
                  <p className="mt-1 text-slate-700">{q.message}</p>
                  {q.clinician_reply && (
                    <p className="mt-1.5 rounded-lg bg-emerald-50 border border-emerald-200 p-2 font-semibold text-emerald-950">
                      Doctor Reply: {q.clinician_reply}
                    </p>
                  )}
                </div>
              ))}
            </div>
          )}
        </section>
      ) : null}

      {/* Next Milestone Preview: Simulated Refill Tracking & Regulatory Gates */}
      <section className="rounded-3xl border border-slate-200 bg-slate-50 p-4 text-xs text-slate-700 space-y-1.5">
        <p className="font-extrabold text-slate-900 flex items-center gap-1.5">
          <ClipboardList className="h-4 w-4 text-teal-700" /> Next Milestone Preview: Simulated Refill Tracking &amp; Pharmacy Gates
        </p>
        <p>
          Run-out estimates are computed from clinician-verified schedules and patient-reported remaining counts with explicit uncertainty. Real refills require clinic review / valid prescription when required, licensed pharmacy verification, availability ETA, and explicit patient confirmation. No automatic orders, substitutions, or checkout are enabled.
        </p>
        <p className="inline-flex items-center gap-1 text-[11px] font-semibold text-amber-800">
          <AlertTriangle className="h-3.5 w-3.5" /> Urgent safety boundary: for severe dizziness, chest pain, or breathing trouble, call 112 immediately — CareRakho is not a 24/7 emergency monitor.
        </p>
        <p className="inline-flex items-center gap-1 text-[11px] text-slate-500 ml-3">
          <PhoneCall className="h-3 w-3" /> Helpline: 112
        </p>
      </section>
    </div>
  );
}
