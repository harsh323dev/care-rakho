"use client";

import { useCallback, useEffect, useState } from "react";
import { AlertOctagon, HeartPulse, LogIn, LogOut, Mic, Pill, PhoneCall, Users } from "lucide-react";
import { AuthModal } from "@/components/AuthModal";
import { FamilyTab } from "@/components/FamilyTab";
import { MedsTab } from "@/components/MedsTab";
import { VoiceTab } from "@/components/VoiceTab";
import type {
  AppLanguage,
  CaregiverGrant,
  FamilyOverviewResponse,
  PrescriptionItem,
  SystemStatus,
  TimelineResponse,
  TodayCareResponse,
  VoiceTurnResponse,
} from "@/lib/types";

type ActiveTab = "voice" | "meds" | "family";

export function CareRakhoApp() {
  const [language, setLanguage] = useState<AppLanguage>("hinglish");
  const [activeTab, setActiveTab] = useState<ActiveTab>("voice");
  const [systemStatus, setSystemStatus] = useState<SystemStatus | null>(null);
  const [familyOverview, setFamilyOverview] = useState<FamilyOverviewResponse | null>(null);
  const [actorSlugOrId, setActorSlugOrId] = useState<string>("ramesh");
  const [selectedProfileId, setSelectedProfileId] = useState<string>("");
  const [todayData, setTodayData] = useState<TodayCareResponse | null>(null);
  const [prescriptions, setPrescriptions] = useState<PrescriptionItem[]>([]);
  const [timeline, setTimeline] = useState<TimelineResponse | null>(null);
  const [lastVoiceReply, setLastVoiceReply] = useState<VoiceTurnResponse | null>(null);
  const [urgentModal, setUrgentModal] = useState<VoiceTurnResponse["urgent_guidance"]>(null);
  const [accessError, setAccessError] = useState<string | null>(null);
  const [authToken, setAuthToken] = useState<string | null>(null);
  const [authModalOpen, setAuthModalOpen] = useState(false);

  useEffect(() => {
    const saved = typeof window !== "undefined" ? window.localStorage.getItem("carerakho_token") : null;
    if (saved) {
      setAuthToken(saved);
    }
  }, []);

  const loadAll = useCallback(
    async (actorOverride?: string, profileOverride?: string, tokenOverride?: string | null) => {
      const actorParam = actorOverride ?? actorSlugOrId;
      const effectiveToken = tokenOverride !== undefined ? tokenOverride : authToken;
      const familyHeaders: HeadersInit = effectiveToken
        ? { Authorization: `Bearer ${effectiveToken}` }
        : {};
      const [statusRes, familyRes] = await Promise.all([
        fetch("/api/v1/system/status", { cache: "no-store" }),
        fetch(`/api/v1/family/overview?actor_user_id=${encodeURIComponent(actorParam)}`, {
          cache: "no-store",
          headers: familyHeaders,
        }),
      ]);

      if (statusRes.ok) {
        setSystemStatus(await statusRes.json());
      }
      if (!familyRes.ok) return;

      const family: FamilyOverviewResponse = await familyRes.json();
      setFamilyOverview(family);

      const actorId = family.active_actor?.id || "";
      const ownProfile = family.members.find((m) => m.is_owner) ?? family.members[0];
      const targetProfileId =
        profileOverride && family.members.some((m) => m.care_profile_id === profileOverride)
          ? profileOverride
          : ownProfile?.care_profile_id || "";

      setSelectedProfileId(targetProfileId);
      if (!actorId || !targetProfileId) return;

      const [todayRes, rxRes, tlRes] = await Promise.all([
        fetch(
          `/api/v1/profiles/${targetProfileId}/today?actor_user_id=${encodeURIComponent(actorId)}`,
          { cache: "no-store" }
        ),
        fetch(
          `/api/v1/profiles/${targetProfileId}/prescriptions?actor_user_id=${encodeURIComponent(actorId)}`,
          { cache: "no-store" }
        ),
        fetch(
          `/api/v1/profiles/${targetProfileId}/timeline?actor_user_id=${encodeURIComponent(actorId)}`,
          { cache: "no-store" }
        ),
      ]);

      if (todayRes.status === 403 || rxRes.status === 403) {
        setAccessError("Access denied: CareCircle consent for this member is currently revoked or restricted.");
        setTodayData(null);
        setPrescriptions([]);
        setTimeline(null);
        return;
      }

      setAccessError(null);
      if (todayRes.ok) setTodayData(await todayRes.json());
      if (rxRes.ok) {
        const rxPayload = await rxRes.json();
        setPrescriptions(rxPayload.prescriptions || []);
      }
      if (tlRes.ok) setTimeline(await tlRes.json());
    },
    [actorSlugOrId, authToken]
  );

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const activeActorId = familyOverview?.active_actor?.id || "";
  const activeMember = familyOverview?.members.find(
    (m) => m.care_profile_id === selectedProfileId
  );

  async function handleActorSwitch(newSlug: string) {
    setActorSlugOrId(newSlug);
    setLastVoiceReply(null);
    await loadAll(newSlug, undefined);
  }

  async function handleProfileSelect(profileId: string) {
    setSelectedProfileId(profileId);
    await loadAll(actorSlugOrId, profileId);
  }

  async function handleVoiceText(text: string): Promise<VoiceTurnResponse | null> {
    if (!activeActorId || !selectedProfileId) return null;
    const form = new FormData();
    form.set("care_profile_id", selectedProfileId);
    form.set("actor_user_id", activeActorId);
    form.set("language", language);
    form.set("transcript", text);
    form.set("auto_commit", "true");

    const res = await fetch("/api/v1/voice/turn", { method: "POST", body: form });
    if (!res.ok) return null;
    const payload: VoiceTurnResponse = await res.json();
    setLastVoiceReply(payload);
    if (payload.is_urgent && payload.urgent_guidance) {
      setUrgentModal(payload.urgent_guidance);
    }
    await loadAll(actorSlugOrId, selectedProfileId);
    return payload;
  }

  async function handleVoiceAudio(blob: Blob): Promise<VoiceTurnResponse | null> {
    if (!activeActorId || !selectedProfileId) return null;
    const form = new FormData();
    form.set("care_profile_id", selectedProfileId);
    form.set("actor_user_id", activeActorId);
    form.set("language", language);
    form.set("auto_commit", "true");
    form.set("audio", blob, "voice.webm");

    const res = await fetch("/api/v1/voice/turn", { method: "POST", body: form });
    if (!res.ok) return null;
    const payload: VoiceTurnResponse = await res.json();
    setLastVoiceReply(payload);
    if (payload.is_urgent && payload.urgent_guidance) {
      setUrgentModal(payload.urgent_guidance);
    }
    await loadAll(actorSlugOrId, selectedProfileId);
    return payload;
  }

  async function handleDoseAction(doseId: string, action: "confirm" | "miss") {
    if (!activeActorId) return;
    await fetch(`/api/v1/dose-events/${doseId}/log`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ actor_user_id: activeActorId, action, source: "button" }),
    });
    await loadAll(actorSlugOrId, selectedProfileId);
  }

  async function handleUploadFile(file: File): Promise<string | null> {
    if (!activeActorId || !selectedProfileId) return null;
    const form = new FormData();
    form.set("actor_user_id", activeActorId);
    form.set("file", file);
    const res = await fetch(`/api/v1/profiles/${selectedProfileId}/prescriptions/upload`, {
      method: "POST",
      body: form,
    });
    const body = await res.json();
    await loadAll(actorSlugOrId, selectedProfileId);
    return body.notice || null;
  }

  async function handleLoadSample(scenario: "allergy_conflict" | "duplicate_paracetamol") {
    if (!activeActorId || !selectedProfileId) return;
    await fetch(`/api/v1/profiles/${selectedProfileId}/prescriptions/sample`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ actor_user_id: activeActorId, scenario }),
    });
    await loadAll(actorSlugOrId, selectedProfileId);
  }

  async function handleCreateManualRx(payload: {
    doctor_name: string;
    brand_name: string;
    strength: string;
    course_type: "fixed_duration" | "ongoing" | "as_needed_sos";
    schedule_slots: string[];
    timing_instruction: string;
    duration_days: number | null;
  }): Promise<string | null> {
    if (!activeActorId || !selectedProfileId) return "No active profile.";
    const res = await fetch(`/api/v1/profiles/${selectedProfileId}/prescriptions/manual`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        actor_user_id: activeActorId,
        doctor_name: payload.doctor_name,
        regimens: [payload],
      }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      return err.detail || "Could not create manual prescription.";
    }
    await loadAll(actorSlugOrId, selectedProfileId);
    return null;
  }

  async function handleAddMember(payload: {
    display_name: string;
    age: number;
    relationship_label: string;
    conditions: string[];
    allergies: string[];
    emergency_contact: string;
  }): Promise<string | null> {
    if (!activeActorId) return "No active user.";
    const res = await fetch("/api/v1/family/members", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ actor_user_id: activeActorId, ...payload }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) return data.detail || "Could not add family member.";
    await loadAll(actorSlugOrId, data.care_profile_id);
    return null;
  }

  async function handleAddAllergy(careProfileId: string, substanceName: string): Promise<string | null> {
    if (!activeActorId) return "No active user.";
    const res = await fetch(`/api/v1/family/profiles/${careProfileId}/allergies`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ actor_user_id: activeActorId, substance_name: substanceName }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      return err.detail || "Could not add allergy.";
    }
    await loadAll(actorSlugOrId, careProfileId);
    return null;
  }

  async function handleInviteCaregiver(payload: {
    care_profile_id: string;
    caregiver_identifier: string;
    relationship_label: string;
  }): Promise<string | null> {
    if (!activeActorId) return "No active user.";
    const res = await fetch("/api/v1/family/caregivers/invite", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ actor_user_id: activeActorId, ...payload }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      return err.detail || "Could not invite caregiver.";
    }
    await loadAll(actorSlugOrId, payload.care_profile_id);
    return null;
  }

  async function handleAuthenticated(
    token: string,
    user: { id: string; slug: string; display_name: string }
  ) {
    if (typeof window !== "undefined") {
      window.localStorage.setItem("carerakho_token", token);
    }
    setAuthToken(token);
    setActorSlugOrId(user.slug);
    setLastVoiceReply(null);
    await loadAll(user.slug, undefined, token);
  }

  async function handleSignOutToDemo() {
    if (typeof window !== "undefined") {
      window.localStorage.removeItem("carerakho_token");
    }
    setAuthToken(null);
    setActorSlugOrId("ramesh");
    setLastVoiceReply(null);
    await loadAll("ramesh", undefined, null);
  }

  async function handleVerifyPrescription(
    rx: PrescriptionItem,
    regimens: Array<{
      regimen_id: string;
      brand_name: string;
      strength: string;
      course_type: "fixed_duration" | "ongoing" | "as_needed_sos";
      schedule_slots: string[];
      timing_instruction: string;
      duration_days: number | null;
      include: boolean;
      confirmed_accurate: boolean;
    }>
  ): Promise<{ ok: boolean; error?: string }> {
    if (!activeActorId) return { ok: false, error: "No active user." };
    const res = await fetch(`/api/v1/prescriptions/${rx.id}/verify`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ actor_user_id: activeActorId, regimens }),
    });
    await loadAll(actorSlugOrId, selectedProfileId);
    if (!res.ok) {
      const errBody = await res.json().catch(() => ({}));
      const detail = errBody.detail;
      const msg =
        typeof detail === "string"
          ? detail
          : detail?.errors?.join(" ") || detail?.message || "Verification blocked.";
      return { ok: false, error: msg };
    }
    return { ok: true };
  }

  async function handleAcknowledgeAlert(alertId: string) {
    if (!activeActorId) return;
    await fetch(
      `/api/v1/family/alerts/${alertId}/acknowledge?actor_user_id=${encodeURIComponent(activeActorId)}`,
      { method: "POST" }
    );
    await loadAll(actorSlugOrId, selectedProfileId);
  }

  async function handleUpdateConsent(
    membershipId: string,
    patch: Partial<
      Pick<
        CaregiverGrant,
        | "status"
        | "can_view_adherence"
        | "can_receive_alerts"
        | "can_verify_rx"
        | "can_view_documents"
      >
    >
  ) {
    if (!activeActorId) return;
    await fetch(`/api/v1/family/consents/${membershipId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ actor_user_id: activeActorId, ...patch }),
    });
    await loadAll(actorSlugOrId, selectedProfileId);
  }

  return (
    <div className="min-h-screen bg-slate-50 pb-16">
      {/* Top Bar */}
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-5xl flex-col gap-3 px-4 py-4 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-center gap-3">
            <div className="flex h-11 w-11 items-center justify-center rounded-2xl bg-teal-700 text-white">
              <HeartPulse className="h-6 w-6" />
            </div>
            <div>
              <h1 className="text-xl font-extrabold tracking-tight text-slate-900">
                CareRakho{" "}
                <span className="text-sm font-medium text-teal-700">
                  अपनों का ख्याल, हर कदम पर
                </span>
              </h1>
              <p className="text-xs text-slate-500">
                {systemStatus
                  ? `AI Mode: ${systemStatus.ai.stt_label}`
                  : "Connecting to CareRakho..."}
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {/* Language Switcher */}
            <div className="inline-flex rounded-xl border border-slate-200 bg-slate-100 p-1 text-xs font-bold">
              {(["hinglish", "hi", "en"] as const).map((lang) => (
                <button
                  key={lang}
                  type="button"
                  onClick={() => setLanguage(lang)}
                  className={`rounded-lg px-2.5 py-1.5 uppercase ${
                    language === lang ? "bg-white text-teal-800 shadow-sm" : "text-slate-600"
                  }`}
                >
                  {lang === "hi" ? "हिंदी" : lang}
                </button>
              ))}
            </div>

            {/* Demo Persona Switcher or Auth Controls */}
            {!authToken ? (
              <>
                <select
                  aria-label="Active User Persona"
                  value={actorSlugOrId}
                  onChange={(e) => handleActorSwitch(e.target.value)}
                  className="min-h-[40px] rounded-xl border border-slate-300 bg-white px-3 text-sm font-semibold text-slate-800"
                >
                  {familyOverview?.users.map((u) => (
                    <option key={u.id} value={u.slug}>
                      Demo: {u.display_name}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  onClick={() => setAuthModalOpen(true)}
                  className="inline-flex min-h-[40px] items-center gap-1.5 rounded-xl bg-slate-900 px-3.5 text-sm font-bold text-white hover:bg-slate-800"
                >
                  <LogIn className="h-4 w-4" /> Sign Up / Login
                </button>
              </>
            ) : (
              <div className="flex items-center gap-2">
                <span className="rounded-xl bg-teal-50 px-3 py-2 text-xs font-bold text-teal-900">
                  Signed in: {familyOverview?.active_actor?.display_name || actorSlugOrId}
                </span>
                <button
                  type="button"
                  onClick={handleSignOutToDemo}
                  className="inline-flex min-h-[40px] items-center gap-1.5 rounded-xl border border-slate-300 bg-white px-3 text-xs font-bold text-slate-700 hover:bg-slate-100"
                >
                  <LogOut className="h-4 w-4" /> Demo Mode
                </button>
              </div>
            )}
          </div>
        </div>

        {/* Navigation Tabs */}
        <nav className="mx-auto flex max-w-5xl gap-2 px-4 pb-3">
          <button
            type="button"
            onClick={() => setActiveTab("voice")}
            className={`inline-flex min-h-[44px] flex-1 items-center justify-center gap-2 rounded-2xl text-sm font-bold transition sm:flex-none sm:px-5 ${
              activeTab === "voice"
                ? "bg-teal-700 text-white"
                : "bg-slate-100 text-slate-700 hover:bg-slate-200"
            }`}
          >
            <Mic className="h-4 w-4" /> Voice & Today
          </button>
          <button
            type="button"
            onClick={() => setActiveTab("meds")}
            className={`inline-flex min-h-[44px] flex-1 items-center justify-center gap-2 rounded-2xl text-sm font-bold transition sm:flex-none sm:px-5 ${
              activeTab === "meds"
                ? "bg-teal-700 text-white"
                : "bg-slate-100 text-slate-700 hover:bg-slate-200"
            }`}
          >
            <Pill className="h-4 w-4" /> CareRx & Safety
          </button>
          <button
            type="button"
            onClick={() => setActiveTab("family")}
            className={`inline-flex min-h-[44px] flex-1 items-center justify-center gap-2 rounded-2xl text-sm font-bold transition sm:flex-none sm:px-5 ${
              activeTab === "family"
                ? "bg-teal-700 text-white"
                : "bg-slate-100 text-slate-700 hover:bg-slate-200"
            }`}
          >
            <Users className="h-4 w-4" /> CareCircle
          </button>
        </nav>
      </header>

      {/* Main Content */}
      <main className="mx-auto max-w-5xl px-4 pt-6">
        {/* Active Safety Disclaimer */}
        <p className="mb-4 rounded-2xl border border-slate-200 bg-white px-4 py-2.5 text-xs text-slate-600">
          <strong>Safety Note:</strong> CareRakho organizes verified prescriptions and flags safety
          risks using synthetic demo data. It never diagnoses or changes treatment—always confirm
          medical decisions with your doctor or pharmacist.
        </p>

        {accessError && (
          <div className="mb-4 rounded-2xl border border-rose-300 bg-rose-50 p-4 text-sm font-semibold text-rose-900">
            {accessError}
          </div>
        )}

        {activeTab === "voice" && (
          <VoiceTab
            language={language}
            todayData={todayData}
            groqEnabled={Boolean(systemStatus?.ai.groq_stt_enabled)}
            onVoiceText={handleVoiceText}
            onVoiceAudio={handleVoiceAudio}
            onDoseAction={handleDoseAction}
            lastVoiceReply={lastVoiceReply}
          />
        )}

        {activeTab === "meds" && (
          <MedsTab
            language={language}
            prescriptions={prescriptions}
            canVerifyRx={Boolean(activeMember?.permissions.can_verify_rx)}
            onUploadFile={handleUploadFile}
            onLoadSample={handleLoadSample}
            onCreateManualRx={handleCreateManualRx}
            onVerifyPrescription={handleVerifyPrescription}
          />
        )}

        {activeTab === "family" && (
          <FamilyTab
            language={language}
            members={familyOverview?.members || []}
            selectedProfileId={selectedProfileId}
            timeline={timeline}
            onSelectProfile={handleProfileSelect}
            onAcknowledgeAlert={handleAcknowledgeAlert}
            onAddMember={handleAddMember}
            onAddAllergy={handleAddAllergy}
            onInviteCaregiver={handleInviteCaregiver}
            onUpdateConsent={handleUpdateConsent}
          />
        )}
      </main>

      <AuthModal
        open={authModalOpen}
        defaultLanguage={language}
        onClose={() => setAuthModalOpen(false)}
        onAuthenticated={handleAuthenticated}
      />

      {/* CareSafe Urgent Symptom Escalation Modal */}
      {urgentModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/70 p-4">
          <div className="w-full max-w-lg rounded-3xl border-4 border-rose-600 bg-white p-6 shadow-2xl">
            <div className="flex items-center gap-3 text-rose-700">
              <AlertOctagon className="h-9 w-9 shrink-0" />
              <h2 className="text-xl font-extrabold">{urgentModal.title}</h2>
            </div>
            <p className="mt-3 text-lg font-medium text-slate-900">
              {language === "en" ? urgentModal.message_en : urgentModal.message_hi}
            </p>
            <p className="mt-2 text-sm text-slate-600">
              {language === "en" ? urgentModal.message_hi : urgentModal.message_en}
            </p>
            <div className="mt-5 flex flex-wrap gap-3">
              <a
                href="tel:112"
                className="inline-flex min-h-[48px] flex-1 items-center justify-center gap-2 rounded-2xl bg-rose-600 px-4 font-bold text-white hover:bg-rose-700"
              >
                <PhoneCall className="h-5 w-5" /> Call 112 / 108
              </a>
              <button
                type="button"
                onClick={() => setUrgentModal(null)}
                className="min-h-[48px] rounded-2xl border border-slate-300 px-5 font-semibold text-slate-800 hover:bg-slate-100"
              >
                Close Guidance
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
