"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertOctagon,
  Bot,
  Clock,
  HeartPulse,
  Link2,
  LogIn,
  LogOut,
  Mic,
  PhoneCall,
  PhoneIncoming,
  PhoneOff,
  Pill,
  Share2,
  ShieldCheck,
  Sparkles,
  Stethoscope,
  Unlink,
  Users,
} from "lucide-react";
import { AuthModal, AuthPanel } from "@/components/AuthModal";
import { ChannelsTab } from "@/components/ChannelsTab";
import { ClinicPortalTab } from "@/components/ClinicPortalTab";
import { FamilyTab } from "@/components/FamilyTab";
import { MedsTab } from "@/components/MedsTab";
import { Modal } from "@/components/Modal";
import { SampleContinuityDemo } from "@/components/SampleContinuityDemo";
import { VoiceTab } from "@/components/VoiceTab";
import { useFlagsmith } from "@/lib/useFlagsmith";
import {
  shareCareRakhoInvite,
  showCareNotification,
  speakCareMessage,
  startCareRingtone,
  stopCareSpeech,
} from "@/lib/careAlerts";
import type {
  AppLanguage,
  CaregiverGrant,
  ChannelEventItem,
  ChannelLinkItem,
  DailyConnectBundle,
  FamilyMomentsResponse,
  FamilyOverviewResponse,
  OcrTrainingStats,
  PrescriptionItem,
  SystemStatus,
  TimelineResponse,
  TodayCareResponse,
  VoiceTurnResponse,
} from "@/lib/types";

type ActiveTab = "voice" | "meds" | "family" | "channels" | "clinic";

export function CareRakhoApp() {
  const [language, setLanguage] = useState<AppLanguage>("hinglish");
  const [activeTab, setActiveTab] = useState<ActiveTab>("voice");
  const [systemStatus, setSystemStatus] = useState<SystemStatus | null>(null);
  const [familyOverview, setFamilyOverview] = useState<FamilyOverviewResponse | null>(null);
  const [actorSlugOrId, setActorSlugOrId] = useState<string>("");
  const [selectedProfileId, setSelectedProfileId] = useState<string>("");
  const [todayData, setTodayData] = useState<TodayCareResponse | null>(null);
  const [prescriptions, setPrescriptions] = useState<PrescriptionItem[]>([]);
  const [timeline, setTimeline] = useState<TimelineResponse | null>(null);
  const [ocrStats, setOcrStats] = useState<OcrTrainingStats | null>(null);
  const [momentsData, setMomentsData] = useState<FamilyMomentsResponse | null>(null);
  const [dailyConnect, setDailyConnect] = useState<DailyConnectBundle | null>(null);
  const [lastVoiceReply, setLastVoiceReply] = useState<VoiceTurnResponse | null>(null);
  const [urgentModal, setUrgentModal] = useState<VoiceTurnResponse["urgent_guidance"]>(null);
  const [accessError, setAccessError] = useState<string | null>(null);
  const [authToken, setAuthToken] = useState<string | null>(null);
  const [authReady, setAuthReady] = useState(false);
  const [authModalOpen, setAuthModalOpen] = useState(false);
  const [profileMenuOpen, setProfileMenuOpen] = useState(false);
  const [channelEvents, setChannelEvents] = useState<ChannelEventItem[]>([]);
  const [channelLinks, setChannelLinks] = useState<ChannelLinkItem[]>([]);
  const [magicLinkBanner, setMagicLinkBanner] = useState<string | null>(null);
  const [idleMinutes, setIdleMinutes] = useState<5 | 15 | 30>(15);
  const [idleWarningSeconds, setIdleWarningSeconds] = useState<number | null>(null);
  const [editingName, setEditingName] = useState("");
  const [savingName, setSavingName] = useState(false);
  const [notificationsEnabled, setNotificationsEnabled] = useState(false);
  const [shareNotice, setShareNotice] = useState<string | null>(null);
  const [demoModalOpen, setDemoModalOpen] = useState(false);
  const { flags: featureFlags } = useFlagsmith();
  const [activeCareCall, setActiveCareCall] = useState<{
    active: boolean;
    script: string;
    answered: boolean;
    seconds: number;
  }>({ active: false, script: "", answered: false, seconds: 0 });
  const ringtoneStopRef = useRef<(() => void) | null>(null);
  const lastActivityRef = useRef<number>(Date.now());
  const initialRoutedRef = useRef(false);
  const systemStatusLoadedRef = useRef(false);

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

      if (!systemStatusLoadedRef.current) {
        const statusRes = await fetch("/api/v1/system/status", { cache: "no-store" });
        if (statusRes.ok) {
          setSystemStatus(await statusRes.json());
          systemStatusLoadedRef.current = true;
        }
      }

      if (!effectiveToken) {
        setAuthToken(null);
        setFamilyOverview(null);
        setTodayData(null);
        setPrescriptions([]);
        setTimeline(null);
        setChannelEvents([]);
        setChannelLinks([]);
        setAuthReady(true);
        return;
      }

      setAuthToken(effectiveToken);
      const familyRes = await fetch(
        `/api/v1/family/overview?actor_user_id=${encodeURIComponent(actorParam)}`,
        {
          cache: "no-store",
          headers: { Authorization: `Bearer ${effectiveToken}` },
        }
      );

      if (!familyRes.ok) {
        if (familyRes.status === 401 && typeof window !== "undefined") {
          window.localStorage.removeItem("carerakho_token");
          setAuthToken(null);
          setFamilyOverview(null);
        } else {
          setMagicLinkBanner("Backend server is waking up — please click Sign In again in a few seconds.");
        }
        setAuthReady(true);
        return;
      }

      const family: FamilyOverviewResponse = await familyRes.json();
      if (!family.active_actor) {
        if (typeof window !== "undefined") {
          window.localStorage.removeItem("carerakho_token");
        }
        setAuthToken(null);
        setFamilyOverview(null);
        setAuthReady(true);
        return;
      }

      setFamilyOverview(family);
      const actorId = family.active_actor.id;
      setActorSlugOrId(family.active_actor.slug);
      const ownProfile = family.members.find((m) => m.is_owner) ?? family.members[0];
      const targetProfileId =
        profileOverride && family.members.some((m) => m.care_profile_id === profileOverride)
          ? profileOverride
          : ownProfile?.care_profile_id || "";

      setSelectedProfileId(targetProfileId);
      setAuthReady(true);
      if (!actorId || !targetProfileId) return;

      const [todayRes, rxRes, tlRes, chRes, linksRes, ocrRes, momentsRes, connectRes] = await Promise.all([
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
        fetch(
          `/api/v1/channels/links?actor_user_id=${encodeURIComponent(actorId)}`,
          { cache: "no-store" }
        ),
        fetch(
          `/api/v1/carerx/training-dataset/stats?care_profile_id=${encodeURIComponent(targetProfileId)}&actor_user_id=${encodeURIComponent(actorId)}`,
          { cache: "no-store" }
        ),
        fetch(
          `/api/v1/family/profiles/${targetProfileId}/moments?actor_user_id=${encodeURIComponent(actorId)}`,
          { cache: "no-store" }
        ),
        fetch(
          `/api/v1/family/profiles/${targetProfileId}/daily-connect?actor_user_id=${encodeURIComponent(actorId)}`,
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
      if (linksRes.ok) {
        const linksPayload = await linksRes.json();
        setChannelLinks(linksPayload.links || []);
      }
      if (ocrRes.ok) setOcrStats(await ocrRes.json());
      if (momentsRes.ok) setMomentsData(await momentsRes.json());
      if (connectRes.ok) setDailyConnect(await connectRes.json());

      // First-time user (0 prescriptions) lands on Rx upload; returning users land on Daily Log & Helpline
      if (routeToDefaultTab || !initialRoutedRef.current) {
        initialRoutedRef.current = true;
        setActiveTab(rxList.length === 0 ? "meds" : "voice");
      }
    },
    [actorSlugOrId]
  );

  useEffect(() => {
    async function bootSession() {
      if (typeof window !== "undefined") {
        const savedMinutes = Number(window.localStorage.getItem("carerakho_idle_minutes") || "15");
        if (savedMinutes === 5 || savedMinutes === 15 || savedMinutes === 30) {
          setIdleMinutes(savedMinutes);
        }

        const params = new URLSearchParams(window.location.search);
        const urlPin = params.get("pin");
        const urlChannel = params.get("channel") || "telegram";
        const urlHandle = params.get("handle") || "";
        const urlTab = params.get("tab") as ActiveTab | null;

        if (urlPin) {
          window.history.replaceState({}, "", window.location.pathname);
          const res = await fetch("/api/v1/auth/channel-pin/login", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              channel: urlChannel,
              sender_handle: urlHandle,
              pin: urlPin,
            }),
          });
          if (res.ok) {
            const data = await res.json();
            const now = Date.now();
            lastActivityRef.current = now;
            window.localStorage.setItem("carerakho_token", data.token);
            window.localStorage.setItem("carerakho_last_activity", String(now));
            setMagicLinkBanner(`Signed in automatically via ${urlChannel}!`);
            await loadAll(data.user.slug, data.care_profile_id || undefined, data.token, true);
            if (urlTab && ["voice", "meds", "family", "channels"].includes(urlTab)) {
              setActiveTab(urlTab);
            }
            return;
          } else {
            setMagicLinkBanner("That Telegram login link expired. Send 'LOGIN' in Telegram for a fresh link.");
          }
        }

        // Enforce privacy inactivity timeout across tab close/reopen
        const storedToken = window.localStorage.getItem("carerakho_token");
        const storedActivity = Number(window.localStorage.getItem("carerakho_last_activity") || "0");
        const timeoutMs =
          (savedMinutes === 5 || savedMinutes === 15 || savedMinutes === 30 ? savedMinutes : 15) *
          60 *
          1000;
        if (storedToken && storedActivity > 0 && Date.now() - storedActivity >= timeoutMs) {
          window.localStorage.removeItem("carerakho_token");
          window.localStorage.removeItem("carerakho_last_activity");
          setMagicLinkBanner("Signed out automatically after inactivity to protect your health privacy.");
        }
      }
      await loadAll();
    }
    void bootSession();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const activeActorId = familyOverview?.active_actor?.id || "";
  const activeMember = familyOverview?.members.find(
    (m) => m.care_profile_id === selectedProfileId
  );

  async function handleProfileSelect(profileId: string) {
    setSelectedProfileId(profileId);
    await loadAll(actorSlugOrId, profileId);
  }

  function buildInstantReply(text: string): VoiceTurnResponse | null {
    if (!todayData) return null;
    const lowered = text.trim().toLowerCase();
    const name = todayData.care_profile.display_name || "Patient";
    const pending = todayData.doses.filter(
      (d) => d.status === "scheduled" || d.status === "unconfirmed_intake"
    );
    const confirmed = todayData.doses.filter((d) => d.status === "confirmed_intake");
    const regimens = todayData.active_regimens || [];

    // Instant <1ms answer for schedule ("Aap kaun si dawai le rahe hain", "Aaj kaunsi dawai")
    if (
      /(kaun\s*si dawai|le rahe|le rahi|chal rahi|dawai batao|meri dawai|leni hai|which medicine|what medicine|which meds|my medicines|aaj ki dawai)/i.test(
        lowered
      )
    ) {
      if (!pending.length && !confirmed.length && !regimens.length) {
        return {
          transcript: text,
          stt_provider: "instant_client",
          nlu_provider: "instant_local_context",
          intent: "ask_schedule",
          needs_confirmation: false,
          is_urgent: false,
          reply_en: `${name}, you have no active medicines scheduled today. Upload or verify a prescription in Rx Upload.`,
          reply_hi: `${name} ji, aaj ke liye koi active dawai schedule nahi hai. Rx Upload tab mein parchi add karein.`,
          candidate_doses: [],
          urgent_guidance: null,
        };
      }
      const pList = pending.map((d) => `${d.brand_name} (${d.slot_label} ${d.scheduled_time_label}, ${d.timing_instruction})`).join("; ");
      const medSummary = pList || regimens.map((r) => `${r.brand_name} (${r.timing_instruction})`).join("; ");
      const doneNote = confirmed.length ? ` Already taken: ${confirmed.map((d) => d.brand_name).join(", ")}.` : "";
      return {
        transcript: text,
        stt_provider: "instant_client",
        nlu_provider: "instant_local_context",
        intent: "ask_schedule",
        needs_confirmation: false,
        is_urgent: false,
        reply_en: `${name}'s medicines today: ${medSummary}.${doneNote}`,
        reply_hi: `${name} ji, aaj ki dawaiyan: ${medSummary}.${doneNote}`,
        candidate_doses: [],
        urgent_guidance: null,
      };
    }

    // Instant <1ms answer for meal timing ("Abhi khana khalu?")
    if (/(khana|khalu|kha lu|khali pet|before food|after food|can i eat)/i.test(lowered)) {
      const beforeFood = pending.filter((d) => /before|empty|khali/i.test(d.timing_instruction));
      if (beforeFood.length > 0) {
        const names = beforeFood.map((d) => `${d.brand_name} (${d.slot_label})`).join(", ");
        return {
          transcript: text,
          stt_provider: "instant_client",
          nlu_provider: "instant_local_context",
          intent: "ask_meal_timing",
          needs_confirmation: false,
          is_urgent: false,
          reply_en: `${name}, wait before eating: take ${names} before food first, then eat after 20–30 minutes.`,
          reply_hi: `${name} ji, khana khane se pehle ${names} le lein, phir 20–30 minute baad khana khayein.`,
          candidate_doses: [],
          urgent_guidance: null,
        };
      }
      return {
        transcript: text,
        stt_provider: "instant_client",
        nlu_provider: "instant_local_context",
        intent: "ask_meal_timing",
        needs_confirmation: false,
        is_urgent: false,
        reply_en: `Yes ${name}, you can eat now! No pre-meal medicines are pending.`,
        reply_hi: `Haan ${name} ji, abhi khana kha sakte hain! Khane se pehle wali koi dawai baaki nahi hai.`,
        candidate_doses: [],
        urgent_guidance: null,
      };
    }

    return null;
  }

  async function handleVoiceText(text: string): Promise<VoiceTurnResponse | null> {
    if (!activeActorId || !selectedProfileId) return null;

    // 1. Instant <1ms response path for common schedule/meal queries (zero network wait for TTS!)
    const instant = buildInstantReply(text);
    if (instant) {
      setLastVoiceReply(instant);
      return instant;
    }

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
    // Refresh doses/alerts in background only when state mutated (never block voice output!)
    if (["confirm_intake", "report_missed", "emergency", "report_symptom"].includes(payload.intent)) {
      void loadAll(actorSlugOrId, selectedProfileId);
    }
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
    if (["confirm_intake", "report_missed", "emergency", "report_symptom"].includes(payload.intent)) {
      void loadAll(actorSlugOrId, selectedProfileId);
    }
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
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      return body.detail || "Could not upload prescription file.";
    }
    await loadAll(actorSlugOrId, selectedProfileId);
    if (body.regimen_count > 0 && Array.isArray(body.extracted_medicines)) {
      return `Extracted ${body.regimen_count} medicine(s): ${body.extracted_medicines.join(", ")}. Review below & tap Verify & Activate Schedule!`;
    }
    return body.notice || null;
  }

  async function handleCreateMoment(payload: {
    care_profile_id: string;
    mood: string;
    prompt_text: string;
    story_text: string;
    song_or_memory_title: string;
    reunion_schedule: string;
    media_file?: File | Blob;
    media_filename?: string;
  }): Promise<string | null> {
    if (!activeActorId) return "No active user.";
    const form = new FormData();
    form.set("actor_user_id", activeActorId);
    form.set("mood", payload.mood);
    form.set("prompt_text", payload.prompt_text);
    form.set("story_text", payload.story_text);
    form.set("song_or_memory_title", payload.song_or_memory_title);
    form.set("reunion_schedule", payload.reunion_schedule);
    if (payload.media_file) {
      form.set("media_file", payload.media_file, payload.media_filename || "moment.webm");
    }
    const res = await fetch(`/api/v1/family/profiles/${payload.care_profile_id}/moments`, {
      method: "POST",
      body: form,
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      return err.detail || "Could not share family moment.";
    }
    await loadAll(actorSlugOrId, selectedProfileId);
    return null;
  }

  async function handleReactMoment(momentId: string, message: string): Promise<string | null> {
    if (!activeActorId) return "No active user.";
    const res = await fetch(`/api/v1/family/moments/${momentId}/react`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ actor_user_id: activeActorId, message }),
    });
    if (!res.ok) return "Could not post reply.";
    await loadAll(actorSlugOrId, selectedProfileId);
    return null;
  }

  async function handleDeleteMoment(momentId: string): Promise<string | null> {
    if (!activeActorId) return "No active user.";
    const res = await fetch(
      `/api/v1/family/moments/${momentId}?actor_user_id=${encodeURIComponent(activeActorId)}`,
      { method: "DELETE" }
    );
    if (!res.ok) return "Could not delete moment.";
    await loadAll(actorSlugOrId, selectedProfileId);
    return null;
  }

  async function handleSendReunionNudge(payload: {
    care_profile_id: string;
    reunion_schedule: string;
    custom_note: string;
  }): Promise<{
    ok: boolean;
    shareText?: string;
    mailtoUrl?: string;
    whatsappUrl?: string;
    telegramShareUrl?: string;
    smsUrl?: string;
    telUrl?: string;
    telegramNotified?: number;
  }> {
    if (!activeActorId) return { ok: false };
    const res = await fetch(`/api/v1/family/profiles/${payload.care_profile_id}/reunion-nudge`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        actor_user_id: activeActorId,
        reunion_schedule: payload.reunion_schedule,
        custom_note: payload.custom_note,
      }),
    });
    if (!res.ok) return { ok: false };
    const data = await res.json().catch(() => ({}));
    await loadAll(actorSlugOrId, selectedProfileId);
    return {
      ok: true,
      shareText: data.share_text || "",
      mailtoUrl: data.mailto_url || "",
      whatsappUrl: data.whatsapp_url || "",
      telegramShareUrl: data.telegram_share_url || "",
      smsUrl: data.sms_url || "",
      telUrl: data.tel_url || "",
      telegramNotified: Number(data.telegram_notified || 0),
    };
  }

  async function handleCreateManualRx(payload: {
    doctor_name: string;
    brand_name: string;
    strength: string;
    course_type: "fixed_duration" | "ongoing" | "as_needed_sos";
    schedule_slots: string[];
    timing_instruction: string;
    duration_days: number | null;
    reminder_time?: string;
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

  async function handleUpdateRegimen(
    regimenId: string,
    payload: {
      brand_name: string;
      strength: string;
      course_type: "fixed_duration" | "ongoing" | "as_needed_sos";
      schedule_slots: string[];
      timing_instruction: string;
      duration_days: number | null;
      reminder_time?: string;
    }
  ): Promise<string | null> {
    if (!activeActorId) return "No active user.";
    const res = await fetch(`/api/v1/regimens/${regimenId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ actor_user_id: activeActorId, ...payload }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      return err.detail || "Could not update medicine.";
    }
    await loadAll(actorSlugOrId, selectedProfileId);
    return null;
  }

  async function handleDeleteRegimen(regimenId: string): Promise<string | null> {
    if (!activeActorId) return "No active user.";
    const res = await fetch(
      `/api/v1/regimens/${regimenId}?actor_user_id=${encodeURIComponent(activeActorId)}`,
      { method: "DELETE" }
    );
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      return err.detail || "Could not delete medicine.";
    }
    await loadAll(actorSlugOrId, selectedProfileId);
    return null;
  }

  async function handleDeletePrescription(prescriptionId: string): Promise<string | null> {
    if (!activeActorId) return "No active user.";
    const res = await fetch(
      `/api/v1/prescriptions/${prescriptionId}?actor_user_id=${encodeURIComponent(activeActorId)}`,
      { method: "DELETE" }
    );
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      return err.detail || "Could not delete prescription.";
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
  }): Promise<{
    ok: boolean;
    message: string;
    emailSent?: boolean;
    mailtoUrl?: string;
    inviteText?: string;
    whatsappUrl?: string;
    telegramShareUrl?: string;
    smsUrl?: string;
    telUrl?: string;
    botJoinLink?: string;
  }> {
    if (!activeActorId) return { ok: false, message: "No active user." };
    const res = await fetch("/api/v1/family/caregivers/invite", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ actor_user_id: activeActorId, ...payload }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      return { ok: false, message: data.detail || "Could not invite caregiver." };
    }
    await loadAll(actorSlugOrId, payload.care_profile_id);
    return {
      ok: true,
      message: data.message || "Invitation processed.",
      emailSent: Boolean(data.email_sent),
      mailtoUrl: data.mailto_url || "",
      inviteText: data.invite_text || "",
      whatsappUrl: data.whatsapp_url || "",
      telegramShareUrl: data.telegram_share_url || "",
      smsUrl: data.sms_url || "",
      telUrl: data.tel_url || "",
      botJoinLink: data.bot_join_link || "",
    };
  }

  async function handleAnswerBrainPuzzle(
    careProfileId: string,
    puzzleId: string,
    selectedIndex: number
  ): Promise<{ correct: boolean; awarded_points: number; total_points: number } | null> {
    if (!activeActorId) return null;
    const res = await fetch(`/api/v1/family/profiles/${careProfileId}/daily-connect/answer`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        actor_user_id: activeActorId,
        puzzle_id: puzzleId,
        selected_index: selectedIndex,
      }),
    });
    if (!res.ok) return null;
    const data = await res.json();
    await loadAll(actorSlugOrId, careProfileId);
    return data;
  }

  async function handleReactDailyConnect(
    careProfileId: string,
    target: "tidbit" | "joke",
    note: string
  ): Promise<void> {
    if (!activeActorId) return;
    await fetch(`/api/v1/family/profiles/${careProfileId}/daily-connect/react`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ actor_user_id: activeActorId, target, note }),
    });
    await loadAll(actorSlugOrId, careProfileId);
  }

  async function handleSimulateChannelMessage(payload: {
    channel: "telegram";
    message_type: "text" | "voice_note" | "rx_photo";
    text?: string;
    file?: File;
  }): Promise<{ reply_hi?: string; reply_en?: string; error?: string; generated_pin?: string }> {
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
    if (!res.ok) return { error: data.detail || "Channel request failed." };
    await loadAll(actorSlugOrId, selectedProfileId);
    return {
      reply_hi: data.reply_hi,
      reply_en: data.reply_en,
      generated_pin: data.generated_pin,
    };
  }

  async function handleDispatchChannelReminder(payload: {
    channel: "telegram";
    simulate_unanswered: boolean;
    stage?: "pre_15m" | "platform_due" | "auto_call_30m" | "caretaker_call_60m";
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
        stage: payload.stage || undefined,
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

  async function handleGenerateLinkCode(
    careProfileId: string
  ): Promise<{ link_code?: string; command?: string; deep_link?: string | null; error?: string }> {
    if (!activeActorId) return { error: "Please sign in first." };
    const res = await fetch("/api/v1/channels/links/code", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        actor_user_id: activeActorId,
        care_profile_id: careProfileId,
        channel: "telegram",
      }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) return { error: data.detail || "Could not generate link code." };
    return {
      link_code: data.link_code,
      command: data.command,
      deep_link: data.deep_link || null,
    };
  }

  async function handleUpdateProfileName(newName: string): Promise<void> {
    const clean = newName.trim();
    if (!clean || !authToken) return;
    setSavingName(true);
    try {
      const res = await fetch("/api/v1/auth/me", {
        method: "PATCH",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${authToken}`,
        },
        body: JSON.stringify({ display_name: clean }),
      });
      if (res.ok) {
        setEditingName("");
        await loadAll(actorSlugOrId, selectedProfileId);
      }
    } finally {
      setSavingName(false);
    }
  }

  async function handleUnlinkChannel(linkId: string): Promise<void> {
    if (!activeActorId) return;
    await fetch(
      `/api/v1/channels/links/${linkId}?actor_user_id=${encodeURIComponent(activeActorId)}`,
      { method: "DELETE" }
    );
    await loadAll(actorSlugOrId, selectedProfileId);
  }

  const dismissCareCall = useCallback(() => {
    ringtoneStopRef.current?.();
    ringtoneStopRef.current = null;
    stopCareSpeech();
    setActiveCareCall({ active: false, script: "", answered: false, seconds: 0 });
  }, []);

  const triggerFreeCareCall = useCallback(
    (customScript?: string) => {
      const pending = (todayData?.doses || []).filter(
        (d) => d.status === "scheduled" || d.status === "unconfirmed_intake"
      );
      const patient =
        todayData?.care_profile.display_name ||
        familyOverview?.active_actor?.display_name ||
        "Friend";
      const medSummary = pending.length
        ? pending.map((d) => `${d.brand_name} (${d.timing_instruction})`).join(", ")
        : "aapki aaj ki scheduled dawai";
      const script =
        customScript ||
        (language === "en"
          ? `Namaste ${patient}, this is your CareRakho medicine reminder call. Please take ${medSummary} and tap Taken to confirm.`
          : `Namaste ${patient} ji! CareRakho se aapki dawai yaad dilane ke liye call hai. Kripya ${medSummary} le lein aur Haan Le Li dabayein.`);

      ringtoneStopRef.current?.();
      ringtoneStopRef.current = startCareRingtone();
      setActiveCareCall({ active: true, script, answered: false, seconds: 0 });
    },
    [todayData, familyOverview, language]
  );

  const answerCareCall = useCallback(() => {
    ringtoneStopRef.current?.();
    ringtoneStopRef.current = null;
    setActiveCareCall((prev) => {
      speakCareMessage(prev.script, language);
      return { ...prev, answered: true };
    });
  }, [language]);

  async function handleEnableNotifications() {
    if (typeof window === "undefined" || !("Notification" in window)) {
      setShareNotice("This browser doesn't support system notifications — Free Care Call rings work right here!");
      globalThis.setTimeout(() => setShareNotice(null), 4000);
      return;
    }
    const perm =
      Notification.permission === "granted"
        ? "granted"
        : await Notification.requestPermission();
    if (perm === "granted") {
      setNotificationsEnabled(true);
      window.localStorage.setItem("carerakho_notifications_enabled", "1");
      const patient =
        todayData?.care_profile.display_name || familyOverview?.active_actor?.display_name || "Friend";
      showCareNotification(
        "CareRakho Reminders Active",
        `Namaste ${patient} ji! Daily medicine alerts and free Care Call reminders are now turned on.`
      );
      setShareNotice("Daily notifications turned on! We'll alert you cleanly at dose times.");
    } else {
      setNotificationsEnabled(false);
      window.localStorage.removeItem("carerakho_notifications_enabled");
      setShareNotice("Notification permission is blocked in browser settings. You can still use Free Care Call & Telegram alerts.");
    }
    window.setTimeout(() => setShareNotice(null), 4500);
  }

  async function handleShareApp() {
    const result = await shareCareRakhoInvite(systemStatus?.ai.channels?.telegram_bot_username);
    if (result === "shared") {
      setShareNotice("Shared! Thanks for spreading CareRakho to your family & friends.");
    } else if (result === "copied") {
      setShareNotice("Invite message & link copied — paste it anywhere to share!");
    } else {
      setShareNotice("Copy this link to share: " + (typeof window !== "undefined" ? window.location.origin : ""));
    }
    window.setTimeout(() => setShareNotice(null), 4000);
  }

  useEffect(() => {
    if (
      typeof window !== "undefined" &&
      "Notification" in window &&
      Notification.permission === "granted" &&
      window.localStorage.getItem("carerakho_notifications_enabled") === "1"
    ) {
      setNotificationsEnabled(true);
    }
  }, []);

  useEffect(() => {
    if (!activeCareCall.active || !activeCareCall.answered) return;
    const id = window.setInterval(() => {
      setActiveCareCall((prev) => ({ ...prev, seconds: prev.seconds + 1 }));
    }, 1000);
    return () => window.clearInterval(id);
  }, [activeCareCall.active, activeCareCall.answered]);

  useEffect(() => {
    if (!notificationsEnabled || !todayData?.doses.length) return;
    const parseDueMinutes = (label: string, slot: string): number => {
      const match = /^(\d{1,2}):(\d{2})\s*(AM|PM)$/i.exec(label.trim());
      if (match) {
        let hh = parseInt(match[1], 10);
        const mm = parseInt(match[2], 10);
        const ampm = match[3].toUpperCase();
        if (ampm === "PM" && hh !== 12) hh += 12;
        if (ampm === "AM" && hh === 12) hh = 0;
        return hh * 60 + mm;
      }
      const s = slot.toLowerCase();
      return s.includes("morning") ? 8 * 60 : s.includes("afternoon") ? 13 * 60 + 30 : 21 * 60;
    };
    const checkSchedule = () => {
      const now = new Date();
      const nowMinutes = now.getHours() * 60 + now.getMinutes();
      const todayKey = now.toISOString().slice(0, 10);
      const pending = todayData.doses.filter(
        (d) => d.status === "scheduled" || d.status === "unconfirmed_intake"
      );
      if (pending.length > 0 && selectedProfileId) {
        void fetch("/api/v1/channels/reminders/run-due", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ care_profile_id: selectedProfileId }),
        }).catch(() => {});
      }
      for (const dose of pending) {
        const dueMinutes = parseDueMinutes(dose.scheduled_time_label, dose.slot_label);
        if (nowMinutes < dueMinutes - 15) continue;
        const isPre = nowMinutes < dueMinutes;
        const firedKey = `carerakho_notified_${todayKey}_${dose.id}_${isPre ? "pre15" : "due"}`;
        if (window.localStorage.getItem(firedKey)) continue;
        window.localStorage.setItem(firedKey, "1");
        showCareNotification(
          isPre
            ? `15-Min Pre-Alert (${dose.scheduled_time_label}): ${dose.brand_name}`
            : `Medicine Time (${dose.scheduled_time_label}): ${dose.brand_name}`,
          isPre
            ? `Namaste ${todayData.care_profile.display_name} ji, ${dose.brand_name} in 15 mins — check Telegram or tap Taken.`
            : `Namaste ${todayData.care_profile.display_name} ji, it's time for ${dose.brand_name} (${dose.timing_instruction}).`
        );
        if (!isPre) {
          triggerFreeCareCall();
        }
        break;
      }
    };
    checkSchedule();
    const interval = window.setInterval(checkSchedule, 60000);
    return () => window.clearInterval(interval);
  }, [notificationsEnabled, todayData, triggerFreeCareCall]);

  const handleAuthenticated = useCallback(
    async (
      token: string,
      user: { id: string; slug: string; display_name: string }
    ) => {
      const now = Date.now();
      lastActivityRef.current = now;
      if (typeof window !== "undefined") {
        window.localStorage.setItem("carerakho_token", token);
        window.localStorage.setItem("carerakho_last_activity", String(now));
      }
      setAuthToken(token);
      setActorSlugOrId(user.slug);
      setSelectedProfileId("");
      setLastVoiceReply(null);
      setIdleWarningSeconds(null);
      setMagicLinkBanner(null);
      await loadAll(user.slug, undefined, token, true);
    },
    [loadAll]
  );

  const handleSignOut = useCallback((notice?: string) => {
    if (typeof window !== "undefined") {
      window.localStorage.removeItem("carerakho_token");
      window.localStorage.removeItem("carerakho_last_activity");
    }
    setProfileMenuOpen(false);
    setIdleWarningSeconds(null);
    setAuthToken(null);
    setFamilyOverview(null);
    setSelectedProfileId("");
    setTodayData(null);
    setPrescriptions([]);
    setTimeline(null);
    setChannelEvents([]);
    setChannelLinks([]);
    setActorSlugOrId("");
    setLastVoiceReply(null);
    initialRoutedRef.current = false;
    if (notice) {
      setMagicLinkBanner(notice);
    }
  }, []);

  const resetActivityTimer = useCallback(() => {
    const now = Date.now();
    lastActivityRef.current = now;
    setIdleWarningSeconds(null);
    if (typeof window !== "undefined") {
      window.localStorage.setItem("carerakho_last_activity", String(now));
    }
  }, []);

  useEffect(() => {
    if (!authToken || !familyOverview?.active_actor) return;

    const timeoutMs = idleMinutes * 60 * 1000;
    const warningMs = 60 * 1000;
    let lastTouchWrite = 0;

    const recordActivity = () => {
      const now = Date.now();
      lastActivityRef.current = now;
      if (now - lastTouchWrite > 5000) {
        lastTouchWrite = now;
        if (typeof window !== "undefined") {
          window.localStorage.setItem("carerakho_last_activity", String(now));
        }
      }
      setIdleWarningSeconds((prev) => (prev !== null ? null : prev));
    };

    const events = ["mousemove", "mousedown", "keydown", "touchstart", "scroll", "click"] as const;
    events.forEach((ev) => window.addEventListener(ev, recordActivity, { passive: true }));

    const checkIdle = () => {
      const storedActivity = Number(window.localStorage.getItem("carerakho_last_activity") || "0");
      const effectiveLast = Math.max(lastActivityRef.current, storedActivity);
      const elapsed = Date.now() - effectiveLast;
      const remaining = timeoutMs - elapsed;

      if (remaining <= 0) {
        handleSignOut("Signed out automatically after inactivity to protect your health privacy.");
      } else if (remaining <= warningMs) {
        setIdleWarningSeconds(Math.ceil(remaining / 1000));
      } else {
        setIdleWarningSeconds(null);
      }
    };

    const onVisibility = () => {
      if (document.visibilityState === "visible") {
        checkIdle();
      }
    };
    document.addEventListener("visibilitychange", onVisibility);
    const interval = window.setInterval(checkIdle, 1000);

    return () => {
      events.forEach((ev) => window.removeEventListener(ev, recordActivity));
      document.removeEventListener("visibilitychange", onVisibility);
      window.clearInterval(interval);
    };
  }, [authToken, familyOverview?.active_actor, idleMinutes, handleSignOut]);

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
      reminder_time?: string;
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

  const isAuthenticated = Boolean(authToken && familyOverview?.active_actor);

  return (
    <div className="min-h-screen overflow-x-hidden bg-slate-50 pb-24 sm:pb-16">
      {/* Top Bar */}
      <header className="glass-header sticky top-0 z-40 shadow-xs">
        <div className="mx-auto flex max-w-5xl flex-col gap-3 px-3 py-3 sm:flex-row sm:items-center sm:justify-between sm:px-4 sm:py-3.5">
          <div className="flex items-center gap-3">
            <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl bg-gradient-to-tr from-teal-700 to-emerald-500 text-white shadow-md shadow-teal-700/25 sm:h-12 sm:w-12">
              <HeartPulse className="h-6 w-6" />
            </div>
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <h1 className="truncate text-lg font-black tracking-tight text-slate-900 sm:text-xl">
                  CareRakho
                </h1>
                <span className="rounded-full bg-teal-100/80 px-2 py-0.5 text-[11px] font-extrabold text-teal-800">
                  Personal Healthcare
                </span>
              </div>
              <p className="truncate text-xs font-semibold text-teal-700">
                Your Personal Healthcare Companion • अपनों का ख्याल, हर कदम पर
              </p>
            </div>
          </div>

          <div className="flex w-full flex-wrap items-center justify-between gap-2 sm:w-auto sm:justify-end">
            {/* Flagsmith Feature Flag: show_demo_button */}
            {featureFlags.show_demo_button?.enabled && (
              <button
                type="button"
                id="flagsmith-demo-button"
                data-testid="flagsmith-demo-button"
                onClick={() => setDemoModalOpen(true)}
                title="Flagsmith Feature Flag: show_demo_button"
                className="inline-flex min-h-[38px] items-center gap-1.5 rounded-xl border border-amber-300 bg-gradient-to-r from-amber-50 to-orange-50 px-3 text-xs font-bold text-amber-900 shadow-xs transition hover:from-amber-100 hover:to-orange-100"
              >
                <Sparkles className="h-3.5 w-3.5 text-amber-600 animate-pulse" />
                <span>Demo Mode</span>
              </button>
            )}

            <button
              type="button"
              onClick={() => void handleShareApp()}
              title="Share CareRakho with family & friends"
              className="inline-flex min-h-[38px] items-center gap-1.5 rounded-xl border border-sky-200 bg-sky-50 px-3 text-xs font-bold text-sky-900 transition hover:bg-sky-100"
            >
              <Share2 className="h-3.5 w-3.5" /> Share
            </button>
            {/* Language Switcher */}
            <div className="inline-flex rounded-xl border border-slate-200 bg-slate-100 p-1 text-xs font-bold shadow-2xs">
              {(["hinglish", "hi", "en"] as const).map((lang) => (
                <button
                  key={lang}
                  type="button"
                  onClick={() => setLanguage(lang)}
                  className={`rounded-lg px-2.5 py-1.5 uppercase transition ${
                    language === lang ? "bg-white text-teal-800 shadow-sm" : "text-slate-600 hover:text-slate-900"
                  }`}
                >
                  {lang === "hi" ? "हिंदी" : lang}
                </button>
              ))}
            </div>

            {!isAuthenticated ? (
              <button
                type="button"
                onClick={() => setAuthModalOpen(true)}
                className="inline-flex min-h-[40px] shrink-0 items-center justify-center gap-2 whitespace-nowrap rounded-xl bg-teal-700 px-4 text-xs font-bold text-white shadow-xs transition hover:bg-teal-800 sm:text-sm"
              >
                <LogIn className="h-4 w-4" /> Sign In / Sign Up
              </button>
            ) : (
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => setProfileMenuOpen(true)}
                  className="inline-flex min-h-[40px] max-w-[180px] items-center justify-center gap-2 whitespace-nowrap rounded-xl border border-teal-200 bg-teal-50 px-3 text-xs font-bold text-teal-900 transition hover:bg-teal-100"
                >
                  <Users className="h-4 w-4 shrink-0" />
                  <span className="truncate">
                    {familyOverview?.active_actor?.display_name || "Profile"}
                  </span>
                </button>
                <button
                  type="button"
                  onClick={() => handleSignOut()}
                  className="inline-flex min-h-[40px] shrink-0 items-center justify-center gap-2 whitespace-nowrap rounded-xl bg-rose-600 px-3 text-xs font-bold text-white shadow-sm transition hover:bg-rose-700"
                >
                  <LogOut className="h-4 w-4" /> Log Out
                </button>
              </div>
            )}
          </div>
        </div>

        {/* Desktop / Tablet Navigation Tabs (shown when signed in) */}
        {isAuthenticated && (
          <nav className="mx-auto hidden max-w-5xl gap-2 px-4 pb-3 sm:flex">
            <button
              type="button"
              onClick={() => setActiveTab("voice")}
              className={`inline-flex min-h-[44px] items-center justify-center gap-2 rounded-2xl px-5 text-sm font-bold transition shadow-2xs ${
                activeTab === "voice"
                  ? "bg-gradient-to-r from-teal-700 to-emerald-700 text-white shadow-md shadow-teal-900/15"
                  : "bg-slate-100 text-slate-700 hover:bg-slate-200"
              }`}
            >
              <Mic className="h-4 w-4" /> Daily Log &amp; Helpline
            </button>
            <button
              type="button"
              onClick={() => setActiveTab("meds")}
              className={`inline-flex min-h-[44px] items-center justify-center gap-2 rounded-2xl px-5 text-sm font-bold transition shadow-2xs ${
                activeTab === "meds"
                  ? "bg-gradient-to-r from-teal-700 to-emerald-700 text-white shadow-md shadow-teal-900/15"
                  : "bg-slate-100 text-slate-700 hover:bg-slate-200"
              }`}
            >
              <Pill className="h-4 w-4" /> Rx Upload &amp; Safety
            </button>
            <button
              type="button"
              onClick={() => setActiveTab("channels")}
              className={`inline-flex min-h-[44px] items-center justify-center gap-2 rounded-2xl px-5 text-sm font-bold transition shadow-2xs ${
                activeTab === "channels"
                  ? "bg-gradient-to-r from-teal-700 to-emerald-700 text-white shadow-md shadow-teal-900/15"
                  : "bg-slate-100 text-slate-700 hover:bg-slate-200"
              }`}
            >
              <Bot className="h-4 w-4" /> Bot &amp; Call
            </button>
            <button
              type="button"
              onClick={() => setActiveTab("family")}
              className={`inline-flex min-h-[44px] items-center justify-center gap-2 rounded-2xl px-5 text-sm font-bold transition shadow-2xs ${
                activeTab === "family"
                  ? "bg-gradient-to-r from-teal-700 to-emerald-700 text-white shadow-md shadow-teal-900/15"
                  : "bg-slate-100 text-slate-700 hover:bg-slate-200"
              }`}
            >
              <Users className="h-4 w-4" /> CareCircle
            </button>
            <button
              type="button"
              onClick={() => setActiveTab("clinic")}
              className={`inline-flex min-h-[44px] items-center justify-center gap-2 rounded-2xl px-5 text-sm font-bold transition shadow-2xs ${
                activeTab === "clinic"
                  ? "bg-gradient-to-r from-teal-700 to-emerald-700 text-white shadow-md shadow-teal-900/15"
                  : "bg-slate-100 text-slate-700 hover:bg-slate-200"
              }`}
            >
              <Stethoscope className="h-4 w-4" /> Clinic Portal
            </button>
          </nav>
        )}
      </header>

      {/* Main Content */}
      <main className="mx-auto max-w-5xl px-3 pt-4 sm:px-4 sm:pt-6">
        {magicLinkBanner && (
          <div className="mb-4 rounded-2xl border border-sky-200 bg-sky-50 px-4 py-3 text-sm font-semibold text-sky-900">
            {magicLinkBanner}
          </div>
        )}
        {shareNotice && !isAuthenticated && (
          <div className="mb-4 rounded-2xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm font-semibold text-emerald-900">
            {shareNotice}
          </div>
        )}

        {!authReady ? (
          <div className="rounded-3xl border border-slate-200 bg-white p-10 text-center text-sm font-semibold text-slate-600 shadow-xs">
            Loading CareRakho...
          </div>
        ) : !isAuthenticated ? (
          /* Primary No-Login Sample Continuity Walkthrough + Sign-In */
          <div className="space-y-6">
            <SampleContinuityDemo />
            <div className="grid gap-6 lg:grid-cols-12 lg:items-start">
            <section className="space-y-4 rounded-[32px] border border-teal-200/80 bg-gradient-to-br from-teal-800 via-teal-700 to-emerald-800 p-6 text-white shadow-xl lg:col-span-6">
              <div className="inline-flex items-center gap-2 rounded-full bg-white/15 px-3 py-1 text-xs font-bold text-teal-50">
                <ShieldCheck className="h-4 w-4 text-emerald-300" /> Your Personal Healthcare Companion
              </div>
              <h2 className="text-2xl font-black tracking-tight sm:text-3xl">
                Your personal medicine &amp; health companion — every single day.
              </h2>
              <p className="text-sm leading-relaxed text-teal-100">
                Stay effortlessly on top of your daily medicines, ask questions out loud in Hindi, Hinglish, or
                English, check prescriptions for allergies or duplicate ingredients, and keep loved ones in the loop.
              </p>

              <div className="space-y-3 pt-1">
                <div className="rounded-2xl bg-white/10 p-3.5 backdrop-blur-xs">
                  <p className="text-sm font-bold text-white">1. Ask in Your Own Voice</p>
                  <p className="mt-0.5 text-xs text-teal-100">
                    Tap the mic and ask <em>&ldquo;Aaj kaunsi dawai leni hai?&rdquo;</em> or <em>&ldquo;Abhi khana khalu?&rdquo;</em> — CareRakho speaks the answer aloud right away.
                  </p>
                </div>
                <div className="rounded-2xl bg-white/10 p-3.5 backdrop-blur-xs">
                  <p className="text-sm font-bold text-white">2. Automatic Prescription Safety Checks</p>
                  <p className="mt-0.5 text-xs text-teal-100">
                    Catches allergy conflicts and duplicate medicine ingredients before a new prescription goes into your daily routine.
                  </p>
                </div>
                <div className="rounded-2xl bg-white/10 p-3.5 backdrop-blur-xs">
                  <p className="text-sm font-bold text-white">3. Free Notifications, Telegram Bot &amp; Care Call</p>
                  <p className="mt-0.5 text-xs text-teal-100">
                    Get free daily browser reminders, spoken Care Call rings, and 1-tap Telegram updates shared with family caregivers.
                  </p>
                </div>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-white/20 bg-white/10 p-3.5">
                <div>
                  <p className="text-xs font-extrabold text-white">
                    Caring for parents or grandparents?
                  </p>
                  <p className="text-[11px] text-teal-100">
                    Send this to a friend or relative: &ldquo;Have you checked CareRakho?&rdquo;
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => void handleShareApp()}
                  className="inline-flex min-h-[38px] items-center gap-1.5 rounded-xl bg-white px-3.5 text-xs font-extrabold text-teal-900 shadow-xs transition hover:bg-teal-50"
                >
                  <Share2 className="h-3.5 w-3.5" /> Share Now
                </button>
              </div>
            </section>

            <section className="rounded-[32px] border border-slate-200 bg-white p-5 shadow-md sm:p-6 lg:col-span-6">
              <AuthPanel
                defaultLanguage={language}
                telegramBotUsername={systemStatus?.ai.channels?.telegram_bot_username}
                onBotUsernameSaved={(uname) => {
                  setSystemStatus((prev) =>
                    prev
                      ? {
                          ...prev,
                          ai: {
                            ...prev.ai,
                            channels: {
                              telegram_live: prev.ai.channels?.telegram_live ?? true,
                              whatsapp_live: prev.ai.channels?.whatsapp_live ?? false,
                              voice_call_live: prev.ai.channels?.voice_call_live ?? false,
                              mcp_enabled: prev.ai.channels?.mcp_enabled ?? true,
                              ...prev.ai.channels,
                              telegram_bot_username: uname,
                            },
                          },
                        }
                      : prev
                  );
                }}
                onAuthenticated={handleAuthenticated}
              />
            </section>
          </div>
          </div>
        ) : (
          <>
            {/* Hero Vitality & Patient Adherence Banner */}
            <section className="mb-5 overflow-hidden rounded-[32px] border border-teal-200/80 bg-gradient-to-br from-teal-800 via-teal-700 to-emerald-800 p-5 text-white shadow-xl shadow-teal-900/10">
              <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-center">
                <div className="flex items-center gap-3.5">
                  <div className="flex h-14 w-14 shrink-0 items-center justify-center rounded-2xl bg-white/15 text-2xl font-black text-white backdrop-blur-md ring-2 ring-white/30">
                    {activeMember?.display_name ? activeMember.display_name.charAt(0).toUpperCase() : "P"}
                  </div>
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <h2 className="text-xl font-extrabold tracking-tight text-white sm:text-2xl">
                        {activeMember?.display_name || "Patient"}
                      </h2>
                      <span className="rounded-full bg-emerald-400/25 px-2.5 py-0.5 text-xs font-bold text-emerald-100 backdrop-blur-xs ring-1 ring-emerald-300/40">
                        {activeMember?.relationship_label || "Self"} • Age {activeMember?.age || 35}
                      </span>
                    </div>
                    <p className="mt-1 text-xs text-teal-100 sm:text-sm">
                      {todayData?.doses.filter((d) => d.status === "confirmed_intake").length ?? 0} of{" "}
                      {todayData?.doses.length ?? 0} doses taken today • Safety Checks On
                    </p>
                  </div>
                </div>

                {/* Quick Telegram & Emergency Shortcut */}
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={() => setActiveTab("channels")}
                    className="inline-flex min-h-[40px] items-center gap-1.5 rounded-xl bg-white/20 px-3.5 text-xs font-bold text-white backdrop-blur-md transition hover:bg-white/30"
                  >
                    <Bot className="h-4 w-4" /> Telegram &amp; Call ({channelLinks.length})
                  </button>
                  <a
                    href="tel:112"
                    className="inline-flex min-h-[40px] items-center gap-1.5 rounded-xl bg-rose-500 px-3.5 text-xs font-bold text-white transition hover:bg-rose-600 shadow-xs"
                  >
                    <PhoneCall className="h-4 w-4" /> 112 SOS
                  </a>
                </div>
              </div>

              {/* 4-Card Vitality Metric Strip */}
              <div className="mt-4 grid grid-cols-2 gap-2.5 pt-3 border-t border-white/15 sm:grid-cols-4">
                <div className="rounded-2xl bg-white/10 p-2.5 backdrop-blur-xs">
                  <span className="text-[10px] font-semibold uppercase tracking-wider text-teal-200">Active Meds</span>
                  <p className="text-sm font-extrabold text-white">
                    {todayData?.active_regimens.length ?? 0} Verified
                  </p>
                </div>
                <div className="rounded-2xl bg-white/10 p-2.5 backdrop-blur-xs">
                  <span className="text-[10px] font-semibold uppercase tracking-wider text-teal-200">Today&apos;s Doses</span>
                  <p className="text-sm font-extrabold text-white">
                    {todayData?.doses.length ?? 0} Scheduled
                  </p>
                </div>
                <div className="rounded-2xl bg-white/10 p-2.5 backdrop-blur-xs">
                  <span className="text-[10px] font-semibold uppercase tracking-wider text-teal-200">Safety Check</span>
                  <p className="text-sm font-extrabold text-emerald-200 flex items-center gap-1">
                    🛡️ Protected
                  </p>
                </div>
                <div className="rounded-2xl bg-white/10 p-2.5 backdrop-blur-xs">
                  <span className="text-[10px] font-semibold uppercase tracking-wider text-teal-200">Telegram Alerts</span>
                  <p className="text-sm font-extrabold text-sky-200 flex items-center gap-1">
                    💬 {channelLinks.length} Linked
                  </p>
                </div>
              </div>
            </section>

            {/* Active Safety Disclaimer */}
            <p className="mb-4 rounded-2xl border border-slate-200 bg-white px-4 py-2.5 text-xs text-slate-600 shadow-2xs">
              <strong>Note:</strong> CareRakho organizes your prescriptions and flags allergy or duplicate
              medicine risks. Always confirm medical decisions with your doctor or pharmacist.
            </p>

            {/* Prompt Telegram users with placeholder name to enter their first name */}
            {familyOverview?.active_actor?.display_name &&
              (familyOverview.active_actor.display_name.startsWith("Patient (") ||
                familyOverview.active_actor.display_name === "CareRakho Friend" ||
                familyOverview.active_actor.display_name.startsWith("@")) && (
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    void handleUpdateProfileName(editingName);
                  }}
                  className="mb-4 flex flex-col gap-2 rounded-2xl border border-sky-300 bg-sky-50 p-4 sm:flex-row sm:items-center sm:justify-between"
                >
                  <div>
                    <p className="text-sm font-bold text-sky-950">
                      Namaste! What should we call you?
                    </p>
                    <p className="text-xs text-sky-900">
                      Enter your first name so Telegram &amp; reminders address you personally.
                    </p>
                  </div>
                  <div className="flex gap-2">
                    <input
                      type="text"
                      required
                      value={editingName}
                      onChange={(e) => setEditingName(e.target.value)}
                      placeholder="Your first name (e.g. Harsh)"
                      className="min-h-[40px] rounded-xl border border-sky-300 bg-white px-3 text-sm text-slate-900"
                    />
                    <button
                      type="submit"
                      disabled={savingName || editingName.trim().length < 2}
                      className="min-h-[40px] rounded-xl bg-sky-700 px-4 text-xs font-bold text-white hover:bg-sky-800 disabled:opacity-50"
                    >
                      {savingName ? "Saving..." : "Save Name"}
                    </button>
                  </div>
                </form>
              )}

            {accessError && (
              <div className="mb-4 rounded-2xl border border-rose-300 bg-rose-50 p-4 text-sm font-semibold text-rose-900 shadow-xs">
                {accessError}
              </div>
            )}

            {activeTab === "voice" && (
              <VoiceTab
                language={language}
                todayData={todayData}
                groqEnabled={Boolean(systemStatus?.ai.groq_stt_enabled)}
                notificationsEnabled={notificationsEnabled}
                shareNotice={shareNotice}
                onEnableNotifications={handleEnableNotifications}
                onTriggerCareCall={() => triggerFreeCareCall()}
                onShareApp={handleShareApp}
                onOpenFamilyMoments={() => setActiveTab("family")}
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
                notificationsEnabled={notificationsEnabled}
                ocrStats={ocrStats}
                rxVisionLabel={systemStatus?.ai.rx_vision_label || ""}
                careProfileId={selectedProfileId}
                actorUserId={activeActorId}
                onEnableNotifications={handleEnableNotifications}
                onUploadFile={handleUploadFile}
                onCreateManualRx={handleCreateManualRx}
                onUpdateRegimen={handleUpdateRegimen}
                onDeleteRegimen={handleDeleteRegimen}
                onDeletePrescription={handleDeletePrescription}
                onVerifyPrescription={handleVerifyPrescription}
              />
            )}

            {activeTab === "channels" && (
              <ChannelsTab
                language={language}
                patientName={activeMember?.display_name || familyOverview?.active_actor?.display_name || "Patient"}
                selectedProfileId={selectedProfileId}
                emergencyContact={todayData?.care_profile.emergency_contact}
                notificationsEnabled={notificationsEnabled}
                channelEvents={channelEvents}
                channelLinks={channelLinks}
                systemStatus={systemStatus}
                onSimulateMessage={handleSimulateChannelMessage}
                onDispatchReminder={handleDispatchChannelReminder}
                onTriggerCareCall={(script) => triggerFreeCareCall(script)}
                onEnableNotifications={handleEnableNotifications}
                onGenerateLinkCode={handleGenerateLinkCode}
                onUnlinkChannel={handleUnlinkChannel}
                onRefresh={() => loadAll(actorSlugOrId, selectedProfileId)}
                onOpenAuthModal={() => setAuthModalOpen(true)}
              />
            )}

            {activeTab === "family" && (
              <FamilyTab
                language={language}
                actorUserId={activeActorId}
                members={familyOverview?.members || []}
                selectedProfileId={selectedProfileId}
                timeline={timeline}
                momentsData={momentsData}
                dailyConnect={dailyConnect}
                onSelectProfile={handleProfileSelect}
                onAcknowledgeAlert={handleAcknowledgeAlert}
                onAddMember={handleAddMember}
                onAddAllergy={handleAddAllergy}
                onInviteCaregiver={handleInviteCaregiver}
                onUpdateConsent={handleUpdateConsent}
                onCreateMoment={handleCreateMoment}
                onReactMoment={handleReactMoment}
                onDeleteMoment={handleDeleteMoment}
                onSendReunionNudge={handleSendReunionNudge}
                onAnswerBrainPuzzle={handleAnswerBrainPuzzle}
                onReactDailyConnect={handleReactDailyConnect}
              />
            )}

            {activeTab === "clinic" && (
              <ClinicPortalTab
                selectedProfileId={selectedProfileId}
                authToken={authToken}
              />
            )}
          </>
        )}
      </main>

      {/* Mobile-First Floating Glass Navigation (shown when signed in) */}
      {isAuthenticated && (
        <nav
          aria-label="Mobile navigation"
          className="glass-panel fixed bottom-3 inset-x-3 z-40 mx-auto grid max-w-md grid-cols-5 rounded-3xl p-1.5 shadow-2xl backdrop-blur-xl sm:hidden"
        >
          <button
            type="button"
            onClick={() => setActiveTab("voice")}
            className={`flex min-h-[48px] flex-col items-center justify-center gap-0.5 rounded-2xl text-[11px] font-extrabold transition ${
              activeTab === "voice"
                ? "bg-gradient-to-r from-teal-700 to-emerald-700 text-white shadow-md shadow-teal-900/20"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            <Mic className="h-4.5 w-4.5" />
            <span>Daily</span>
          </button>
          <button
            type="button"
            onClick={() => setActiveTab("meds")}
            className={`flex min-h-[48px] flex-col items-center justify-center gap-0.5 rounded-2xl text-[11px] font-extrabold transition ${
              activeTab === "meds"
                ? "bg-gradient-to-r from-teal-700 to-emerald-700 text-white shadow-md shadow-teal-900/20"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            <Pill className="h-4.5 w-4.5" />
            <span>Rx Upload</span>
          </button>
          <button
            type="button"
            onClick={() => setActiveTab("channels")}
            className={`flex min-h-[48px] flex-col items-center justify-center gap-0.5 rounded-2xl text-[11px] font-extrabold transition ${
              activeTab === "channels"
                ? "bg-gradient-to-r from-teal-700 to-emerald-700 text-white shadow-md shadow-teal-900/20"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            <Bot className="h-4.5 w-4.5" />
            <span>Bot &amp; Call</span>
          </button>
          <button
            type="button"
            onClick={() => setActiveTab("family")}
            className={`flex min-h-[48px] flex-col items-center justify-center gap-0.5 rounded-2xl text-[11px] font-extrabold transition ${
              activeTab === "family"
                ? "bg-gradient-to-r from-teal-700 to-emerald-700 text-white shadow-md shadow-teal-900/20"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            <Users className="h-4.5 w-4.5" />
            <span>CareCircle</span>
          </button>
          <button
            type="button"
            onClick={() => setActiveTab("clinic")}
            className={`flex min-h-[48px] flex-col items-center justify-center gap-0.5 rounded-2xl text-[11px] font-extrabold transition ${
              activeTab === "clinic"
                ? "bg-gradient-to-r from-teal-700 to-emerald-700 text-white shadow-md shadow-teal-900/20"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            <Stethoscope className="h-4.5 w-4.5" />
            <span>Clinic</span>
          </button>
        </nav>
      )}

      {/* Account Profile Menu Dialog */}
      <Modal open={profileMenuOpen} onClose={() => setProfileMenuOpen(false)}>
        <div className="flex flex-col space-y-1.5 pr-8">
          <h2 className="text-xl font-extrabold tracking-tight text-slate-900">
            {familyOverview?.active_actor?.display_name || "Your Profile"}
          </h2>
          <p className="text-xs text-slate-600">
            Handle: @{familyOverview?.active_actor?.slug || actorSlugOrId} • Signed-in Account
          </p>
        </div>

        {/* Edit First Name directly inside Profile Modal */}
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void handleUpdateProfileName(editingName);
          }}
          className="mt-3 flex gap-2"
        >
          <input
            type="text"
            value={editingName}
            onChange={(e) => setEditingName(e.target.value)}
            placeholder="Update your first name..."
            className="min-h-[38px] flex-1 rounded-xl border border-slate-300 bg-white px-3 text-xs text-slate-900"
          />
          <button
            type="submit"
            disabled={savingName || editingName.trim().length < 2}
            className="min-h-[38px] rounded-xl bg-teal-700 px-3 text-xs font-bold text-white hover:bg-teal-800 disabled:opacity-50"
          >
            {savingName ? "Saving..." : "Save Name"}
          </button>
        </form>

        {/* Linked Telegram inside Profile Modal for instant unlink */}
        <div className="mt-4 rounded-2xl border border-slate-200 bg-slate-50 p-3">
          <div className="flex items-center gap-1.5 text-xs font-bold text-slate-800">
            <Link2 className="h-3.5 w-3.5 text-sky-700" /> Linked Telegram Accounts
          </div>
          {channelLinks.length === 0 ? (
            <p className="mt-1.5 text-xs text-slate-500">
              No Telegram account linked yet.
            </p>
          ) : (
            <div className="mt-2 space-y-1.5">
              {channelLinks.map((lk) => (
                <div
                  key={lk.id}
                  className="flex items-center justify-between gap-2 rounded-xl bg-white px-2.5 py-2 text-xs ring-1 ring-slate-200"
                >
                  <span className="truncate font-semibold text-slate-800">
                    {lk.channel.toUpperCase()}: {lk.display_label}
                  </span>
                  <button
                    type="button"
                    onClick={() => void handleUnlinkChannel(lk.id)}
                    className="inline-flex shrink-0 items-center gap-1 rounded-lg bg-rose-50 px-2 py-1 text-[11px] font-bold text-rose-700 hover:bg-rose-100"
                  >
                    <Unlink className="h-3 w-3" /> Unlink
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Privacy Auto-Logout Timer Selector */}
        <div className="mt-3 rounded-2xl border border-slate-200 bg-slate-50 p-3">
          <div className="flex items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1.5 text-xs font-bold text-slate-800">
              <Clock className="h-3.5 w-3.5 text-teal-700" /> Auto-Logout on Inactivity
            </span>
            <div className="flex gap-1">
              {([5, 15, 30] as const).map((mins) => (
                <button
                  key={mins}
                  type="button"
                  onClick={() => {
                    setIdleMinutes(mins);
                    if (typeof window !== "undefined") {
                      window.localStorage.setItem("carerakho_idle_minutes", String(mins));
                    }
                    resetActivityTimer();
                  }}
                  className={`rounded-lg px-2 py-1 text-[11px] font-bold transition ${
                    idleMinutes === mins
                      ? "bg-teal-700 text-white"
                      : "bg-white text-slate-700 ring-1 ring-slate-200 hover:bg-slate-100"
                  }`}
                >
                  {mins}m
                </button>
              ))}
            </div>
          </div>
          <p className="mt-1 text-[11px] text-slate-500">
            Locks automatically after {idleMinutes} mins idle (with 60s warning) to protect patient records.
          </p>
        </div>

        <div className="mt-4 space-y-2">
          <button
            type="button"
            className="inline-flex min-h-[44px] w-full items-center justify-start gap-2 rounded-2xl border border-slate-300 bg-white px-4 py-2 text-sm font-bold text-slate-800 transition hover:bg-slate-100"
            onClick={() => {
              setProfileMenuOpen(false);
              setActiveTab("family");
            }}
          >
            <Users className="h-4 w-4" /> Manage Family Members &amp; Allergies
          </button>
          <button
            type="button"
            className="inline-flex min-h-[44px] w-full items-center justify-start gap-2 rounded-2xl border border-slate-300 bg-white px-4 py-2 text-sm font-bold text-slate-800 transition hover:bg-slate-100"
            onClick={() => {
              setProfileMenuOpen(false);
              setActiveTab("channels");
            }}
          >
            <Bot className="h-4 w-4" /> Open Telegram, Bot &amp; Unlink Hub
          </button>
          <button
            type="button"
            className="inline-flex min-h-[44px] w-full items-center justify-center gap-2 rounded-2xl bg-rose-600 px-4 py-2 text-sm font-bold text-white shadow-sm transition hover:bg-rose-700"
            onClick={() => handleSignOut()}
          >
            <LogOut className="h-4 w-4" /> Log Out
          </button>
        </div>
      </Modal>

      {/* Privacy Inactivity Countdown Warning Modal */}
      <Modal
        open={idleWarningSeconds !== null}
        onClose={resetActivityTimer}
        className="max-w-md border-2 border-amber-400"
      >
        <div className="flex items-center gap-3 pr-8 text-amber-800">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-amber-100 text-amber-800">
            <Clock className="h-5 w-5" />
          </div>
          <div>
            <h2 className="text-lg font-extrabold text-slate-900">
              Privacy Auto-Logout Warning
            </h2>
            <p className="text-xs font-semibold text-amber-900">
              Signing out in {idleWarningSeconds ?? 0}s due to inactivity
            </p>
          </div>
        </div>
        <p className="mt-3 text-sm text-slate-600">
          For your family&apos;s health privacy, CareRakho locks idle sessions after {idleMinutes} minutes.
          Tap below to stay signed in.
        </p>
        <div className="mt-4 flex gap-2">
          <button
            type="button"
            onClick={resetActivityTimer}
            className="inline-flex min-h-[44px] flex-1 items-center justify-center rounded-2xl bg-teal-700 px-4 text-sm font-bold text-white hover:bg-teal-800"
          >
            Stay Signed In
          </button>
          <button
            type="button"
            onClick={() => handleSignOut("Signed out for privacy.")}
            className="inline-flex min-h-[44px] items-center justify-center rounded-2xl border border-rose-200 bg-rose-50 px-4 text-sm font-bold text-rose-800 hover:bg-rose-100"
          >
            Log Out Now
          </button>
        </div>
      </Modal>

      <AuthModal
        open={authModalOpen}
        defaultLanguage={language}
        telegramBotUsername={systemStatus?.ai.channels?.telegram_bot_username}
        onBotUsernameSaved={(uname) => {
          setSystemStatus((prev) =>
            prev
              ? {
                  ...prev,
                  ai: {
                    ...prev.ai,
                    channels: {
                      telegram_live: prev.ai.channels?.telegram_live ?? true,
                      whatsapp_live: prev.ai.channels?.whatsapp_live ?? false,
                      voice_call_live: prev.ai.channels?.voice_call_live ?? false,
                      mcp_enabled: prev.ai.channels?.mcp_enabled ?? true,
                      ...prev.ai.channels,
                      telegram_bot_username: uname,
                    },
                  },
                }
              : prev
          );
        }}
        onClose={() => setAuthModalOpen(false)}
        onAuthenticated={handleAuthenticated}
      />

      {/* CareSafe Urgent Symptom Escalation Modal */}
      <Modal
        open={Boolean(urgentModal)}
        onClose={() => setUrgentModal(null)}
        className="border-4 border-rose-600"
      >
        {urgentModal && (
          <>
            <div className="flex items-center gap-3 pr-8 text-rose-700">
              <AlertOctagon className="h-9 w-9 shrink-0" />
              <h2 className="text-xl font-extrabold tracking-tight text-rose-900">
                {urgentModal.title}
              </h2>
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
                className="inline-flex min-h-[48px] items-center justify-center gap-2 rounded-2xl border border-slate-300 bg-white px-5 py-2.5 text-base font-bold text-slate-800 transition hover:bg-slate-100"
              >
                Close Guidance
              </button>
            </div>
          </>
        )}
      </Modal>

      {/* Free Live Voice Care Call Reminder Modal */}
      <Modal
        open={activeCareCall.active}
        onClose={dismissCareCall}
        className="max-w-md border-2 border-emerald-500 bg-slate-950 text-white"
      >
        <div className="flex flex-col items-center py-2 text-center">
          <span className="text-xs font-bold uppercase tracking-wider text-emerald-400">
            {activeCareCall.answered
              ? `Care Call Active (${activeCareCall.seconds}s)`
              : "Incoming CareRakho Voice Reminder..."}
          </span>

          <div className="animate-call-wave relative mt-5 flex h-20 w-20 items-center justify-center rounded-full bg-gradient-to-tr from-emerald-600 to-teal-400 text-white shadow-2xl">
            <PhoneCall className="h-9 w-9" />
          </div>

          <h2 className="mt-4 text-xl font-extrabold text-white">
            CareRakho Medicine Call
          </h2>
          <p className="mt-1 text-xs text-slate-300">
            Free Spoken Reminder • {activeMember?.display_name || "Patient"}
          </p>

          <div className="mt-5 w-full rounded-2xl bg-white/10 p-3.5 text-xs text-slate-100">
            <p className="font-medium leading-relaxed">&ldquo;{activeCareCall.script}&rdquo;</p>
          </div>

          <div className="mt-6 flex w-full items-center justify-around gap-3">
            {!activeCareCall.answered ? (
              <>
                <button
                  type="button"
                  onClick={answerCareCall}
                  className="inline-flex min-h-[52px] flex-1 items-center justify-center gap-2 rounded-2xl bg-emerald-600 px-4 text-sm font-extrabold text-white shadow-lg hover:bg-emerald-500"
                >
                  <PhoneIncoming className="h-5 w-5" /> Answer &amp; Listen
                </button>
                <button
                  type="button"
                  onClick={dismissCareCall}
                  className="inline-flex min-h-[52px] items-center justify-center gap-2 rounded-2xl bg-rose-600 px-4 text-sm font-bold text-white shadow-lg hover:bg-rose-500"
                >
                  <PhoneOff className="h-5 w-5" /> Dismiss
                </button>
              </>
            ) : (
              <div className="flex w-full flex-col gap-2.5">
                <button
                  type="button"
                  onClick={async () => {
                    const nextPending = todayData?.doses.find(
                      (d) => d.status === "scheduled" || d.status === "unconfirmed_intake"
                    );
                    if (nextPending) {
                      await handleDoseAction(nextPending.id, "confirm");
                    } else {
                      await handleVoiceText("Haan, dawai le li");
                    }
                    dismissCareCall();
                  }}
                  className="min-h-[48px] w-full rounded-2xl bg-emerald-600 py-3 text-sm font-extrabold text-white shadow-md hover:bg-emerald-500"
                >
                  ✓ Haan, Dawai Le Li (Confirm)
                </button>
                <div className="flex gap-2">
                  {todayData?.care_profile.emergency_contact && (
                    <a
                      href={`tel:${todayData.care_profile.emergency_contact}`}
                      className="inline-flex min-h-[44px] flex-1 items-center justify-center gap-1.5 rounded-xl bg-teal-700 px-3 text-xs font-bold text-white hover:bg-teal-600"
                    >
                      <PhoneCall className="h-4 w-4" /> Call Family
                    </a>
                  )}
                  <button
                    type="button"
                    onClick={dismissCareCall}
                    className="inline-flex min-h-[44px] flex-1 items-center justify-center gap-1.5 rounded-xl bg-rose-600 px-3 text-xs font-bold text-white hover:bg-rose-500"
                  >
                    <PhoneOff className="h-4 w-4" /> End Call
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      </Modal>

      {/* Flagsmith show_demo_button Interactive Walkthrough Modal */}
      <Modal open={demoModalOpen} onClose={() => setDemoModalOpen(false)}>
        <div className="flex flex-col space-y-3 pr-6">
          <div className="flex items-center gap-2.5 text-amber-800">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-amber-100 text-amber-800">
              <Sparkles className="h-5 w-5" />
            </div>
            <div>
              <h2 className="text-xl font-extrabold text-slate-900">
                CareRakho Demo Mode ⚡
              </h2>
              <p className="text-xs text-slate-500">
                Powered by Flagsmith feature flag: <code className="font-mono text-teal-700">show_demo_button</code>
              </p>
            </div>
          </div>
          <div className="rounded-xl border border-amber-200 bg-amber-50/70 p-3.5 text-xs text-slate-700 space-y-2">
            <p className="font-semibold text-slate-900">
              Flagsmith Feature Flag is Evaluated &amp; Active!
            </p>
            <p>
              This button and modal are gated behind the Flagsmith feature toggle <code className="font-mono bg-white px-1 py-0.5 rounded border">show_demo_button</code> in environment <code className="font-mono bg-white px-1 py-0.5 rounded border">AzqdETgWUj9MFmw77XHJg8</code>.
            </p>
            <div className="rounded-lg bg-white p-2.5 border border-amber-200/80 font-mono text-[11px] space-y-1">
              <div>Environment ID: AzqdETgWUj9MFmw77XHJg8</div>
              <div>Flag: show_demo_button</div>
              <div>Status: {featureFlags.show_demo_button?.enabled ? "ENABLED" : "DISABLED"}</div>
            </div>
          </div>
          <button
            type="button"
            onClick={() => setDemoModalOpen(false)}
            className="w-full rounded-xl bg-teal-700 py-2.5 text-xs font-bold text-white shadow-xs hover:bg-teal-800"
          >
            Close Demo Info
          </button>
        </div>
      </Modal>
    </div>
  );
}
