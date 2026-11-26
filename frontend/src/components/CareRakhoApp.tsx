"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { AlertOctagon, Bot, HeartPulse, LogIn, LogOut, Mic, Pill, PhoneCall, Users } from "lucide-react";
import { AuthModal } from "@/components/AuthModal";
import { ChannelsTab } from "@/components/ChannelsTab";
import { FamilyTab } from "@/components/FamilyTab";
import { MedsTab } from "@/components/MedsTab";
import { VoiceTab } from "@/components/VoiceTab";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import type {
  AppLanguage,
  CaregiverGrant,
  ChannelEventItem,
  FamilyOverviewResponse,
  PrescriptionItem,
  SystemStatus,
  TimelineResponse,
  TodayCareResponse,
  VoiceTurnResponse,
} from "@/lib/types";

type ActiveTab = "voice" | "meds" | "family" | "channels";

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
  const [profileMenuOpen, setProfileMenuOpen] = useState(false);
  const [channelEvents, setChannelEvents] = useState<ChannelEventItem[]>([]);
  const initialRoutedRef = useRef(false);

  const loadAll = useCallback(
    async (
      actorOverride?: string,
      profileOverride?: string,
      tokenOverride?: string | null,
      routeToDefaultTab = false
    ) => {
      const actorParam = actorOverride ?? actorSlugOrId;
      const storedToken =
        typeof window !== "undefined" ? window.localStorage.getItem("carerakho_token") : null;
      const effectiveToken = tokenOverride !== undefined ? tokenOverride : storedToken;
      if (effectiveToken) {
        setAuthToken(effectiveToken);
      }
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

      // If stored auth token expired or no longer matches an account, fall back cleanly to Demo Mode
      if (effectiveToken && family.active_actor && ["ramesh", "sunita", "priya"].includes(family.active_actor.slug)) {
        if (typeof window !== "undefined") {
          window.localStorage.removeItem("carerakho_token");
        }
        setAuthToken(null);
      }

      const actorId = family.active_actor?.id || "";
      const ownProfile = family.members.find((m) => m.is_owner) ?? family.members[0];
      const targetProfileId =
        profileOverride && family.members.some((m) => m.care_profile_id === profileOverride)
          ? profileOverride
          : ownProfile?.care_profile_id || "";

      setSelectedProfileId(targetProfileId);
      if (!actorId || !targetProfileId) return;

      const [todayRes, rxRes, tlRes, chRes] = await Promise.all([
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
        fetch(
          `/api/v1/profiles/${targetProfileId}/channels?actor_user_id=${encodeURIComponent(actorId)}`,
          { cache: "no-store" }
        ),
      ]);

      if (todayRes.status === 403 || rxRes.status === 403) {
        setAccessError("Access denied: CareCircle consent for this member is currently revoked or restricted.");
        setTodayData(null);
        setPrescriptions([]);
        setTimeline(null);
        setChannelEvents([]);
        return;
      }

      setAccessError(null);
      if (todayRes.ok) setTodayData(await todayRes.json());
      let rxList: PrescriptionItem[] = [];
      if (rxRes.ok) {
        const rxPayload = await rxRes.json();
        rxList = rxPayload.prescriptions || [];
        setPrescriptions(rxList);
      }
      if (tlRes.ok) setTimeline(await tlRes.json());
      if (chRes.ok) {
        const chPayload = await chRes.json();
        setChannelEvents(chPayload.events || []);
      }

      // First-time user (0 prescriptions) lands on Rx image upload; returning users land on Daily Log & Helpline
      if (routeToDefaultTab || !initialRoutedRef.current) {
        initialRoutedRef.current = true;
        setActiveTab(rxList.length === 0 ? "meds" : "voice");
      }
    },
    [actorSlugOrId]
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

  async function handleSimulateChannelMessage(payload: {
    channel: "whatsapp" | "telegram";
    message_type: "text" | "voice_note" | "rx_photo";
    text?: string;
    file?: File;
  }): Promise<{ reply_hi?: string; reply_en?: string; error?: string }> {
    if (!activeActorId || !selectedProfileId) return { error: "No active profile." };
    const form = new FormData();
    form.set("care_profile_id", selectedProfileId);
    form.set("actor_user_id", activeActorId);
    form.set("channel", payload.channel);
    form.set("message_type", payload.message_type);
    if (payload.text) form.set("text", payload.text);
    if (payload.file) form.set("file", payload.file);

    const res = await fetch("/api/v1/channels/simulate", { method: "POST", body: form });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) return { error: data.detail || "Channel simulation failed." };
    await loadAll(actorSlugOrId, selectedProfileId);
    return { reply_hi: data.reply_hi, reply_en: data.reply_en };
  }

  async function handleDispatchChannelReminder(payload: {
    channel: "whatsapp" | "telegram";
    simulate_unanswered: boolean;
  }): Promise<{ status?: string; reminder_text?: string; call_script?: string; error?: string }> {
    if (!activeActorId || !selectedProfileId) return { error: "No active profile." };
    const res = await fetch("/api/v1/channels/reminders/dispatch", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        actor_user_id: activeActorId,
        care_profile_id: selectedProfileId,
        channel: payload.channel,
        simulate_unanswered: payload.simulate_unanswered,
      }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) return { error: data.detail || "Reminder dispatch failed." };
    await loadAll(actorSlugOrId, selectedProfileId);
    return {
      status: data.status,
      reminder_text: data.reminder_text,
      call_script: data.voice_call?.call_script,
    };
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
    setSelectedProfileId("");
    setLastVoiceReply(null);
    await loadAll(user.slug, undefined, token, true);
  }

  async function handleSignOutToDemo() {
    if (typeof window !== "undefined") {
      window.localStorage.removeItem("carerakho_token");
    }
    setProfileMenuOpen(false);
    setAuthToken(null);
    setSelectedProfileId("");
    setTodayData(null);
    setPrescriptions([]);
    setTimeline(null);
    setChannelEvents([]);
    setActorSlugOrId("ramesh");
    setLastVoiceReply(null);
    await loadAll("ramesh", undefined, null, true);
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
    <div className="min-h-screen overflow-x-hidden bg-slate-50 pb-24 sm:pb-16">
      {/* Top Bar */}
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-5xl flex-col gap-3 px-3 py-3 sm:flex-row sm:items-center sm:justify-between sm:px-4 sm:py-4">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl bg-teal-700 text-white sm:h-11 sm:w-11">
              <HeartPulse className="h-5 w-5 sm:h-6 sm:w-6" />
            </div>
            <div className="min-w-0">
              <h1 className="truncate text-lg font-extrabold tracking-tight text-slate-900 sm:text-xl">
                CareRakho{" "}
                <span className="text-xs font-medium text-teal-700 sm:text-sm">
                  अपनों का ख्याल, हर कदम पर
                </span>
              </h1>
              <p className="truncate text-xs text-slate-500">
                {systemStatus
                  ? `AI: ${systemStatus.ai.stt_label}`
                  : "Connecting to CareRakho..."}
              </p>
            </div>
          </div>

          <div className="flex w-full flex-wrap items-center justify-between gap-2 sm:w-auto sm:justify-end">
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
              <div className="flex flex-1 items-center justify-end gap-2 sm:flex-initial">
                <select
                  aria-label="Active User Persona"
                  value={actorSlugOrId}
                  onChange={(e) => handleActorSwitch(e.target.value)}
                  className="min-h-[40px] max-w-[165px] flex-1 rounded-xl border border-slate-300 bg-white px-2.5 text-xs font-semibold text-slate-800 sm:max-w-none sm:px-3 sm:text-sm"
                >
                  {familyOverview?.users.map((u) => (
                    <option key={u.id} value={u.slug}>
                      Demo: {u.display_name}
                    </option>
                  ))}
                </select>
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  onClick={() => setAuthModalOpen(true)}
                  className="min-h-[40px] shrink-0 sm:px-3.5 sm:text-sm"
                >
                  <LogIn className="h-4 w-4" /> Sign In / Up
                </Button>
              </div>
            ) : (
              <div className="flex items-center gap-2">
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => setProfileMenuOpen(true)}
                  className="min-h-[40px] max-w-[160px] bg-teal-50 text-teal-900 hover:bg-teal-100"
                >
                  <Users className="h-4 w-4 shrink-0" />
                  <span className="truncate">
                    {familyOverview?.active_actor?.display_name || actorSlugOrId}
                  </span>
                </Button>
                <Button
                  type="button"
                  variant="destructive"
                  size="sm"
                  onClick={handleSignOutToDemo}
                  className="min-h-[40px] shrink-0"
                >
                  <LogOut className="h-4 w-4" /> Log Out
                </Button>
              </div>
            )}
          </div>
        </div>

        {/* Desktop / Tablet Navigation Tabs */}
        <nav className="mx-auto hidden max-w-5xl gap-2 px-4 pb-3 sm:flex">
          <button
            type="button"
            onClick={() => setActiveTab("voice")}
            className={`inline-flex min-h-[44px] items-center justify-center gap-2 rounded-2xl px-5 text-sm font-bold transition ${
              activeTab === "voice"
                ? "bg-teal-700 text-white"
                : "bg-slate-100 text-slate-700 hover:bg-slate-200"
            }`}
          >
            <Mic className="h-4 w-4" /> Daily Log & Helpline
          </button>
          <button
            type="button"
            onClick={() => setActiveTab("meds")}
            className={`inline-flex min-h-[44px] items-center justify-center gap-2 rounded-2xl px-5 text-sm font-bold transition ${
              activeTab === "meds"
                ? "bg-teal-700 text-white"
                : "bg-slate-100 text-slate-700 hover:bg-slate-200"
            }`}
          >
            <Pill className="h-4 w-4" /> Rx Upload & Safety
          </button>
          <button
            type="button"
            onClick={() => setActiveTab("channels")}
            className={`inline-flex min-h-[44px] items-center justify-center gap-2 rounded-2xl px-5 text-sm font-bold transition ${
              activeTab === "channels"
                ? "bg-teal-700 text-white"
                : "bg-slate-100 text-slate-700 hover:bg-slate-200"
            }`}
          >
            <Bot className="h-4 w-4" /> Bot & Calls
          </button>
          <button
            type="button"
            onClick={() => setActiveTab("family")}
            className={`inline-flex min-h-[44px] items-center justify-center gap-2 rounded-2xl px-5 text-sm font-bold transition ${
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
      <main className="mx-auto max-w-5xl px-3 pt-4 sm:px-4 sm:pt-6">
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
            isFirstRun={prescriptions.length === 0}
            onUploadFile={handleUploadFile}
            onLoadSample={handleLoadSample}
            onCreateManualRx={handleCreateManualRx}
            onVerifyPrescription={handleVerifyPrescription}
          />
        )}

        {activeTab === "channels" && (
          <ChannelsTab
            language={language}
            patientName={activeMember?.display_name || familyOverview?.active_actor?.display_name || "Patient"}
            channelEvents={channelEvents}
            systemStatus={systemStatus}
            onSimulateMessage={handleSimulateChannelMessage}
            onDispatchReminder={handleDispatchChannelReminder}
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

      {/* Mobile-First Sticky Bottom Navigation */}
      <nav
        aria-label="Mobile navigation"
        className="fixed inset-x-0 bottom-0 z-40 grid grid-cols-4 border-t border-slate-200 bg-white/95 px-1.5 py-1.5 shadow-[0_-4px_16px_rgba(15,23,42,0.06)] backdrop-blur sm:hidden"
      >
        <button
          type="button"
          onClick={() => setActiveTab("voice")}
          className={`flex min-h-[50px] flex-col items-center justify-center gap-0.5 rounded-xl text-[11px] font-bold ${
            activeTab === "voice" ? "bg-teal-50 text-teal-800" : "text-slate-600"
          }`}
        >
          <Mic className="h-5 w-5" />
          <span>Daily</span>
        </button>
        <button
          type="button"
          onClick={() => setActiveTab("meds")}
          className={`flex min-h-[50px] flex-col items-center justify-center gap-0.5 rounded-xl text-[11px] font-bold ${
            activeTab === "meds" ? "bg-teal-50 text-teal-800" : "text-slate-600"
          }`}
        >
          <Pill className="h-5 w-5" />
          <span>Rx Upload</span>
        </button>
        <button
          type="button"
          onClick={() => setActiveTab("channels")}
          className={`flex min-h-[50px] flex-col items-center justify-center gap-0.5 rounded-xl text-[11px] font-bold ${
            activeTab === "channels" ? "bg-teal-50 text-teal-800" : "text-slate-600"
          }`}
        >
          <Bot className="h-5 w-5" />
          <span>Bot & Call</span>
        </button>
        <button
          type="button"
          onClick={() => setActiveTab("family")}
          className={`flex min-h-[50px] flex-col items-center justify-center gap-0.5 rounded-xl text-[11px] font-bold ${
            activeTab === "family" ? "bg-teal-50 text-teal-800" : "text-slate-600"
          }`}
        >
          <Users className="h-5 w-5" />
          <span>CareCircle</span>
        </button>
      </nav>

      {/* Account Profile Menu Dialog */}
      <Dialog open={profileMenuOpen} onOpenChange={setProfileMenuOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{familyOverview?.active_actor?.display_name || "Your Profile"}</DialogTitle>
            <DialogDescription>
              Handle: @{familyOverview?.active_actor?.slug || actorSlugOrId} • Signed-in Account
            </DialogDescription>
          </DialogHeader>
          <div className="mt-4 space-y-2">
            <Button
              type="button"
              variant="outline"
              className="w-full justify-start"
              onClick={() => {
                setProfileMenuOpen(false);
                setActiveTab("family");
              }}
            >
              <Users className="h-4 w-4" /> Manage Family Members & Allergies
            </Button>
            <Button
              type="button"
              variant="outline"
              className="w-full justify-start"
              onClick={() => {
                setProfileMenuOpen(false);
                setActiveTab("channels");
              }}
            >
              <Bot className="h-4 w-4" /> Open WhatsApp / Telegram & Call Hub
            </Button>
            <Button
              type="button"
              variant="destructive"
              className="w-full"
              onClick={handleSignOutToDemo}
            >
              <LogOut className="h-4 w-4" /> Log Out to Demo Mode
            </Button>
          </div>
        </DialogContent>
      </Dialog>

      <AuthModal
        open={authModalOpen}
        defaultLanguage={language}
        onClose={() => setAuthModalOpen(false)}
        onAuthenticated={handleAuthenticated}
      />

      {/* CareSafe Urgent Symptom Escalation Modal */}
      <Dialog open={Boolean(urgentModal)} onOpenChange={(open) => !open && setUrgentModal(null)}>
        {urgentModal && (
          <DialogContent className="border-4 border-rose-600">
            <DialogHeader>
              <div className="flex items-center gap-3 text-rose-700">
                <AlertOctagon className="h-9 w-9 shrink-0" />
                <DialogTitle className="text-rose-900">{urgentModal.title}</DialogTitle>
              </div>
            </DialogHeader>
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
              <Button
                type="button"
                variant="outline"
                size="lg"
                onClick={() => setUrgentModal(null)}
              >
                Close Guidance
              </Button>
            </div>
          </DialogContent>
        )}
      </Dialog>
    </div>
  );
}
