"use client";

import { useRef, useState } from "react";
import {
  Brain,
  CalendarHeart,
  Check,
  ClipboardCopy,
  Copy,
  FileClock,
  Heart,
  Mail,
  MessageCircle,
  Mic,
  Newspaper,
  PhoneCall,
  RefreshCw,
  Send,
  ShieldCheck,
  ShieldOff,
  Smile,
  Sparkles,
  Square,
  Trash2,
  Trophy,
  UserPlus,
  Users,
  Video,
} from "lucide-react";
import type {
  AppLanguage,
  CaregiverGrant,
  DailyConnectBundle,
  FamilyMemberCard,
  FamilyMomentsResponse,
  TimelineResponse,
} from "@/lib/types";

interface InviteResultState {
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
}

interface FamilyTabProps {
  language: AppLanguage;
  actorUserId: string;
  members: FamilyMemberCard[];
  selectedProfileId: string;
  timeline: TimelineResponse | null;
  momentsData: FamilyMomentsResponse | null;
  dailyConnect: DailyConnectBundle | null;
  onSelectProfile: (profileId: string) => void;
  onAcknowledgeAlert: (alertId: string) => Promise<void>;
  onAddMember: (payload: {
    display_name: string;
    age: number;
    relationship_label: string;
    conditions: string[];
    allergies: string[];
    emergency_contact: string;
  }) => Promise<string | null>;
  onAddAllergy: (careProfileId: string, substanceName: string) => Promise<string | null>;
  onInviteCaregiver: (payload: {
    care_profile_id: string;
    caregiver_identifier: string;
    relationship_label: string;
  }) => Promise<InviteResultState>;
  onUpdateConsent: (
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
  ) => Promise<void>;
  onCreateMoment: (payload: {
    care_profile_id: string;
    mood: string;
    prompt_text: string;
    story_text: string;
    song_or_memory_title: string;
    reunion_schedule: string;
    media_file?: File | Blob;
    media_filename?: string;
  }) => Promise<string | null>;
  onReactMoment: (momentId: string, message: string) => Promise<string | null>;
  onDeleteMoment: (momentId: string) => Promise<string | null>;
  onSendReunionNudge: (payload: {
    care_profile_id: string;
    reunion_schedule: string;
    custom_note: string;
  }) => Promise<{
    ok: boolean;
    shareText?: string;
    mailtoUrl?: string;
    whatsappUrl?: string;
    telegramShareUrl?: string;
    smsUrl?: string;
    telUrl?: string;
    telegramNotified?: number;
  }>;
  onAnswerBrainPuzzle?: (
    careProfileId: string,
    puzzleId: string,
    selectedIndex: number
  ) => Promise<{ correct: boolean; awarded_points: number; total_points: number } | null>;
  onReactDailyConnect?: (
    careProfileId: string,
    target: "tidbit" | "joke",
    note: string
  ) => Promise<void>;
}

export function FamilyTab({
  language,
  actorUserId,
  members,
  selectedProfileId,
  timeline,
  momentsData,
  dailyConnect,
  onSelectProfile,
  onAcknowledgeAlert,
  onAddMember,
  onAddAllergy,
  onInviteCaregiver,
  onUpdateConsent,
  onCreateMoment,
  onReactMoment,
  onDeleteMoment,
  onSendReunionNudge,
  onAnswerBrainPuzzle,
  onReactDailyConnect,
}: FamilyTabProps) {
  const [showAddMember, setShowAddMember] = useState(false);
  const [newName, setNewName] = useState("");
  const [newAge, setNewAge] = useState("60");
  const [newRel, setNewRel] = useState("Mother");
  const [newConds, setNewConds] = useState("");
  const [newAllergies, setNewAllergies] = useState("");
  const [newEmergency, setNewEmergency] = useState("112");
  const [allergyInput, setAllergyInput] = useState("");
  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRel, setInviteRel] = useState("Family Caregiver");
  const [feedback, setFeedback] = useState<string | null>(null);
  const [inviteResult, setInviteResult] = useState<InviteResultState | null>(null);
  const [inviting, setInviting] = useState(false);
  const [copiedInvite, setCopiedInvite] = useState(false);
  const [copiedSummary, setCopiedSummary] = useState(false);

  // Family Moments, Stories, 1-Min Song/Video & Friendly Reunion Reminder states
  const [promptIdx, setPromptIdx] = useState(0);
  const [mood, setMood] = useState("happy");
  const [storyText, setStoryText] = useState("");
  const [songTitle, setSongTitle] = useState("");
  const [reunionSchedule, setReunionSchedule] = useState(
    momentsData?.reunion_schedule || "Sundays 07:00 PM — Family Catch-Up Call"
  );
  const [reunionNote, setReunionNote] = useState("");
  const [nudgeResult, setNudgeResult] = useState<{
    shareText?: string;
    mailtoUrl?: string;
    whatsappUrl?: string;
    telegramShareUrl?: string;
    smsUrl?: string;
    telUrl?: string;
    telegramNotified?: number;
  } | null>(null);
  const [tidbitNote, setTidbitNote] = useState("");
  const [quizFeedback, setQuizFeedback] = useState<Record<string, string>>({});
  const [nudgeBusy, setNudgeBusy] = useState(false);
  const [momentMediaFile, setMomentMediaFile] = useState<File | Blob | null>(null);
  const [momentMediaName, setMomentMediaName] = useState("");
  const [recordingMode, setRecordingMode] = useState<"audio" | "video" | null>(null);
  const [recordingSec, setRecordingSec] = useState(0);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const recTimerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const [postingMoment, setPostingMoment] = useState(false);
  const [momentNotice, setMomentNotice] = useState<string | null>(null);
  const [replyDrafts, setReplyDrafts] = useState<Record<string, string>>({});

  const prompts = momentsData?.prompts?.length
    ? momentsData.prompts
    : [
        "Write a short childhood memory about your kids or share how your day went today.",
        "Aaj ka din kaisa raha? Apne bachchon ya family ke liye ek chhoti khushi ya aashirvaad likhein.",
      ];
  const activePrompt = prompts[promptIdx % prompts.length];

  function stopMomentRecording() {
    if (recTimerRef.current) {
      clearInterval(recTimerRef.current);
      recTimerRef.current = null;
    }
    if (recorderRef.current && recorderRef.current.state !== "inactive") {
      recorderRef.current.stop();
    }
    setRecordingMode(null);
  }

  async function startMomentRecording(kind: "audio" | "video") {
    if (typeof navigator === "undefined" || !navigator.mediaDevices) {
      setMomentNotice("Browser recording unavailable — attach an audio or video file instead.");
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia(
        kind === "video" ? { audio: true, video: { facingMode: "user" } } : { audio: true }
      );
      const chunks: Blob[] = [];
      const rec = new MediaRecorder(stream);
      rec.ondataavailable = (ev) => {
        if (ev.data.size > 0) chunks.push(ev.data);
      };
      rec.onstop = () => {
        stream.getTracks().forEach((t) => t.stop());
        const mime = kind === "video" ? "video/webm" : "audio/webm";
        const blob = new Blob(chunks, { type: mime });
        setMomentMediaFile(blob);
        setMomentMediaName(kind === "video" ? "family-1min-video.webm" : "family-1min-song.webm");
      };
      recorderRef.current = rec;
      rec.start();
      setRecordingMode(kind);
      setRecordingSec(0);
      recTimerRef.current = setInterval(() => {
        setRecordingSec((prev) => {
          if (prev >= 59) {
            stopMomentRecording();
            return 60;
          }
          return prev + 1;
        });
      }, 1000);
    } catch {
      setMomentNotice("Camera/Mic permission blocked — you can still write your story or upload a short clip!");
    }
  }

  const selectedMember =
    members.find((m) => m.care_profile_id === selectedProfileId) ?? members[0] ?? null;

  async function handleCopySummary() {
    if (!selectedMember) return;
    const summaryLines = [
      `CareRakho Doctor Visit Summary — ${selectedMember.display_name} (${selectedMember.age} yrs)`,
      `Conditions: ${selectedMember.conditions.join(", ") || "None recorded"}`,
      `Allergies: ${selectedMember.allergies.join(", ") || "None recorded"}`,
      selectedMember.dose_summary
        ? `Today's Adherence: ${selectedMember.dose_summary.confirmed}/${selectedMember.dose_summary.total} confirmed, ${selectedMember.dose_summary.missed} missed`
        : "Adherence: Restricted",
      `Recent Timeline Events:`,
      ...(timeline?.events.slice(0, 5).map((ev) => `- ${ev.title}: ${ev.summary} [${ev.provenance}]`) || []),
    ];
    await navigator.clipboard?.writeText(summaryLines.join("\n"));
    setCopiedSummary(true);
    setTimeout(() => setCopiedSummary(false), 2500);
  }

  return (
    <div className="space-y-6">
      {/* Multi-Patient Family Overview */}
      <section className="rounded-3xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <div className="flex items-center gap-2">
              <Users className="h-6 w-6 text-teal-700" />
              <h2 className="text-xl font-bold text-slate-900">
                CareCircle — Family Health Overview
              </h2>
            </div>
            <p className="mt-1 text-sm text-slate-600">
              Every member manages their own health and can hold consent-scoped caregiver visibility.
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            {selectedMember && (
              <button
                type="button"
                onClick={handleCopySummary}
                className="inline-flex min-h-[42px] items-center gap-1.5 rounded-xl border border-slate-300 bg-white px-3.5 text-sm font-semibold text-slate-800 hover:bg-slate-100"
              >
                <ClipboardCopy className="h-4 w-4" />
                {copiedSummary ? "Copied Summary!" : "Copy Doctor Summary"}
              </button>
            )}
            <button
              type="button"
              onClick={() => setShowAddMember((prev) => !prev)}
              className="inline-flex min-h-[42px] items-center gap-1.5 rounded-xl bg-teal-700 px-4 text-sm font-bold text-white hover:bg-teal-800"
            >
              <UserPlus className="h-4 w-4" /> Add Family Member
            </button>
          </div>
        </div>

        {showAddMember && (
          <form
            onSubmit={async (e) => {
              e.preventDefault();
              if (!newName.trim()) return;
              const err = await onAddMember({
                display_name: newName.trim(),
                age: parseInt(newAge, 10) || 60,
                relationship_label: newRel.trim() || "Parent",
                conditions: newConds.split(",").map((s) => s.trim()).filter(Boolean),
                allergies: newAllergies.split(",").map((s) => s.trim()).filter(Boolean),
                emergency_contact: newEmergency.trim() || "112",
              });
              if (err) {
                setFeedback(err);
              } else {
                setNewName("");
                setNewConds("");
                setNewAllergies("");
                setShowAddMember(false);
                setFeedback("Added family member profile.");
              }
            }}
            className="mt-4 grid gap-3 rounded-2xl border border-teal-200 bg-teal-50/40 p-4 sm:grid-cols-3"
          >
            <input
              type="text"
              required
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              placeholder="Name (e.g. Maa / Dadaji)"
              className="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm"
            />
            <input
              type="number"
              min={1}
              max={120}
              required
              value={newAge}
              onChange={(e) => setNewAge(e.target.value)}
              placeholder="Age"
              className="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm"
            />
            <input
              type="text"
              value={newRel}
              onChange={(e) => setNewRel(e.target.value)}
              placeholder="Relationship (Mother, Father...)"
              className="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm"
            />
            <input
              type="text"
              value={newConds}
              onChange={(e) => setNewConds(e.target.value)}
              placeholder="Conditions (Diabetes, BP...)"
              className="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm"
            />
            <input
              type="text"
              value={newAllergies}
              onChange={(e) => setNewAllergies(e.target.value)}
              placeholder="Allergies (Penicillin, Sulfa...)"
              className="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm"
            />
            <div className="flex gap-2">
              <input
                type="text"
                value={newEmergency}
                onChange={(e) => setNewEmergency(e.target.value)}
                placeholder="Emergency phone"
                className="flex-1 rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm"
              />
              <button
                type="submit"
                className="rounded-xl bg-teal-700 px-4 py-2 text-sm font-bold text-white hover:bg-teal-800"
              >
                Save
              </button>
            </div>
          </form>
        )}

        {feedback && <p className="mt-3 text-sm font-semibold text-teal-800">{feedback}</p>}

        <div className="mt-4 grid gap-4 md:grid-cols-3">
          {members.map((member) => {
            const isSelected = member.care_profile_id === selectedProfileId;
            const urgentCount = member.alerts.filter((a) => a.severity === "urgent").length;

            return (
              <button
                key={member.care_profile_id}
                type="button"
                onClick={() => onSelectProfile(member.care_profile_id)}
                className={`rounded-2xl border p-4 text-left transition ${
                  isSelected
                    ? "border-teal-600 bg-teal-50/70 ring-2 ring-teal-200"
                    : "border-slate-200 bg-white hover:border-teal-300"
                }`}
              >
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <span className="text-xs font-bold uppercase tracking-wide text-teal-800">
                      {member.relationship_label}
                    </span>
                    <h3 className="text-lg font-bold text-slate-900">
                      {member.display_name}{" "}
                      <span className="text-sm font-normal text-slate-500">({member.age})</span>
                    </h3>
                  </div>
                  {urgentCount > 0 && (
                    <span className="rounded-full bg-rose-600 px-2.5 py-1 text-xs font-bold text-white">
                      {urgentCount} Urgent
                    </span>
                  )}
                </div>

                {!member.consent_active ? (
                  <p className="mt-3 rounded-xl bg-slate-100 p-2 text-xs font-semibold text-slate-700">
                    Consent revoked by patient
                  </p>
                ) : member.dose_summary ? (
                  <div className="mt-3 flex flex-wrap gap-2 text-xs font-semibold">
                    <span className="rounded-lg bg-emerald-100 px-2 py-1 text-emerald-800">
                      ✓ {member.dose_summary.confirmed}/{member.dose_summary.total} Confirmed
                    </span>
                    {member.dose_summary.missed > 0 && (
                      <span className="rounded-lg bg-rose-100 px-2 py-1 text-rose-800">
                        ✕ {member.dose_summary.missed} Missed
                      </span>
                    )}
                    {member.dose_summary.unconfirmed > 0 && (
                      <span className="rounded-lg bg-amber-100 px-2 py-1 text-amber-900">
                        ? {member.dose_summary.unconfirmed} Pending
                      </span>
                    )}
                  </div>
                ) : (
                  <p className="mt-3 text-xs text-slate-500">Adherence view restricted</p>
                )}

                {member.allergies.length > 0 && (
                  <p className="mt-2 text-xs font-medium text-rose-800">
                    Allergies: {member.allergies.join(", ")}
                  </p>
                )}
              </button>
            );
          })}
        </div>
      </section>

      {/* Active Alerts for Selected Member */}
      {selectedMember && (
        <section className="rounded-3xl border border-slate-200 bg-white p-6 shadow-sm">
          <h3 className="text-lg font-bold text-slate-900">
            Active Alerts — {selectedMember.display_name}
          </h3>
          {selectedMember.alerts.length === 0 ? (
            <p className="mt-2 text-sm text-slate-500">No unacknowledged alerts.</p>
          ) : (
            <div className="mt-3 space-y-3">
              {selectedMember.alerts.map((alert) => (
                <div
                  key={alert.id}
                  className={`flex flex-col justify-between gap-3 rounded-2xl border p-4 sm:flex-row sm:items-center ${
                    alert.severity === "urgent"
                      ? "border-rose-300 bg-rose-50"
                      : "border-amber-200 bg-amber-50"
                  }`}
                >
                  <div>
                    <p className="font-bold text-slate-900">{alert.title}</p>
                    <p className="mt-1 text-sm text-slate-800">
                      {language === "en" ? alert.message_en : alert.message_hi}
                    </p>
                    <p className="mt-1 text-xs text-slate-500">{alert.source_citation}</p>
                  </div>
                  <button
                    type="button"
                    onClick={() => onAcknowledgeAlert(alert.id)}
                    className="inline-flex min-h-[44px] shrink-0 items-center gap-1.5 rounded-xl bg-white px-4 text-sm font-semibold text-slate-800 shadow-sm hover:bg-slate-100"
                  >
                    <Check className="h-4 w-4" /> Acknowledge
                  </button>
                </div>
              ))}
            </div>
          )}
        </section>
      )}

      {/* Owner Profile Allergies, Caregiver Invite & Consent Controls */}
      {selectedMember && selectedMember.is_owner && (
        <section className="rounded-3xl border border-teal-200 bg-white p-6 shadow-sm">
          <div className="flex items-center gap-2">
            <ShieldCheck className="h-5 w-5 text-teal-700" />
            <h3 className="text-lg font-bold text-slate-900">
              Allergy Guard, Caregiver Invite & Revocable Consent
            </h3>
          </div>
          <p className="mt-1 text-sm text-slate-600">
            Add allergies to arm CareSafe blocking, or grant/revoke caregiver access anytime.
          </p>

          <div className="mt-4 grid gap-3 sm:grid-cols-2">
            <form
              onSubmit={async (e) => {
                e.preventDefault();
                if (!allergyInput.trim()) return;
                const err = await onAddAllergy(selectedMember.care_profile_id, allergyInput.trim());
                setFeedback(err || `Added allergy "${allergyInput.trim()}" to CareSafe guard.`);
                if (!err) setAllergyInput("");
              }}
              className="flex flex-col gap-2 sm:flex-row"
            >
              <input
                type="text"
                value={allergyInput}
                onChange={(e) => setAllergyInput(e.target.value)}
                placeholder="Add allergy (e.g. Penicillin, Sulfa)"
                className="min-w-0 flex-1 rounded-xl border border-slate-300 px-3 py-2 text-sm"
              />
              <button
                type="submit"
                className="min-h-[40px] shrink-0 rounded-xl bg-rose-700 px-3.5 py-2 text-sm font-bold text-white hover:bg-rose-800"
              >
                + Allergy
              </button>
            </form>

            <form
              onSubmit={async (e) => {
                e.preventDefault();
                if (!inviteEmail.trim() || inviting) return;
                setInviting(true);
                setInviteResult(null);
                try {
                  const res = await onInviteCaregiver({
                    care_profile_id: selectedMember.care_profile_id,
                    caregiver_identifier: inviteEmail.trim(),
                    relationship_label: inviteRel.trim() || "Family Caregiver",
                  });
                  setInviteResult(res);
                  if (res.ok) setInviteEmail("");
                } finally {
                  setInviting(false);
                }
              }}
              className="flex flex-col gap-2 sm:flex-row"
            >
              <input
                type="text"
                value={inviteEmail}
                onChange={(e) => setInviteEmail(e.target.value)}
                placeholder="Phone (+91...), @Telegram, or Email"
                className="min-w-0 flex-1 rounded-xl border border-slate-300 px-3 py-2 text-sm"
              />
              <div className="flex gap-2">
                <input
                  type="text"
                  value={inviteRel}
                  onChange={(e) => setInviteRel(e.target.value)}
                  placeholder="Role"
                  className="min-w-0 flex-1 rounded-xl border border-slate-300 px-2.5 py-2 text-sm sm:w-28 sm:flex-initial"
                />
                <button
                  type="submit"
                  disabled={inviting || !inviteEmail.trim()}
                  className="min-h-[40px] shrink-0 rounded-xl bg-teal-700 px-3.5 py-2 text-sm font-bold text-white hover:bg-teal-800 disabled:opacity-50"
                >
                  {inviting ? "Sending..." : "Invite"}
                </button>
              </div>
            </form>
          </div>

          {inviteResult && (
            <div
              className={`mt-3 rounded-2xl border p-3.5 text-xs ${
                inviteResult.ok && inviteResult.emailSent
                  ? "border-emerald-200 bg-emerald-50 text-emerald-950"
                  : inviteResult.ok
                    ? "border-amber-200 bg-amber-50 text-amber-950"
                    : "border-rose-200 bg-rose-50 text-rose-900"
              }`}
            >
              <p className="font-semibold">{inviteResult.message}</p>
              {inviteResult.ok && (
                <div className="mt-2.5 flex flex-wrap gap-2">
                  {inviteResult.whatsappUrl && (
                    <a
                      href={inviteResult.whatsappUrl}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex min-h-[34px] items-center gap-1.5 rounded-xl bg-emerald-600 px-3 font-bold text-white hover:bg-emerald-700"
                    >
                      <MessageCircle className="h-3.5 w-3.5" /> Send via WhatsApp
                    </a>
                  )}
                  {inviteResult.telegramShareUrl && (
                    <a
                      href={inviteResult.telegramShareUrl}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex min-h-[34px] items-center gap-1.5 rounded-xl bg-sky-600 px-3 font-bold text-white hover:bg-sky-700"
                    >
                      <Send className="h-3.5 w-3.5" /> Share via Telegram Bot
                    </a>
                  )}
                  {inviteResult.smsUrl && (
                    <a
                      href={inviteResult.smsUrl}
                      className="inline-flex min-h-[34px] items-center gap-1.5 rounded-xl border border-slate-300 bg-white px-3 font-bold text-slate-800 hover:bg-slate-100"
                    >
                      SMS Invite
                    </a>
                  )}
                  {inviteResult.telUrl && (
                    <a
                      href={inviteResult.telUrl}
                      className="inline-flex min-h-[34px] items-center gap-1.5 rounded-xl border border-slate-300 bg-white px-3 font-bold text-slate-800 hover:bg-slate-100"
                    >
                      <PhoneCall className="h-3.5 w-3.5" /> Call
                    </a>
                  )}
                  {!inviteResult.emailSent && inviteResult.mailtoUrl && (
                    <a
                      href={inviteResult.mailtoUrl}
                      className="inline-flex min-h-[34px] items-center gap-1.5 rounded-xl bg-teal-700 px-3 font-bold text-white hover:bg-teal-800"
                    >
                      <Mail className="h-3.5 w-3.5" /> Open Gmail / Mail App
                    </a>
                  )}
                  {inviteResult.inviteText && (
                    <button
                      type="button"
                      onClick={async () => {
                        try {
                          await navigator.clipboard?.writeText(inviteResult.inviteText || "");
                          setCopiedInvite(true);
                          setTimeout(() => setCopiedInvite(false), 2000);
                        } catch {
                          // Ignore clipboard block
                        }
                      }}
                      className="inline-flex min-h-[34px] items-center gap-1.5 rounded-xl border border-slate-300 bg-white px-3 font-bold text-slate-800 hover:bg-slate-100"
                    >
                      {copiedInvite ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
                      {copiedInvite ? "Copied!" : "Copy Invite Message"}
                    </button>
                  )}
                </div>
              )}
            </div>
          )}

          {selectedMember.caregiver_grants.length > 0 && (
          <div className="mt-4 space-y-4">
            {selectedMember.caregiver_grants.map((grant) => (
              <div
                key={grant.membership_id}
                className="rounded-2xl border border-slate-200 bg-slate-50 p-4"
              >
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <p className="font-bold text-slate-900">
                      {grant.caregiver_name} ({grant.relationship_label})
                    </p>
                    <p className="text-xs font-semibold uppercase text-slate-600">
                      Status: {grant.status}
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() =>
                      onUpdateConsent(grant.membership_id, {
                        status: grant.status === "active" ? "revoked" : "active",
                      })
                    }
                    className={`inline-flex min-h-[42px] items-center gap-1.5 rounded-xl px-4 text-sm font-bold ${
                      grant.status === "active"
                        ? "bg-rose-600 text-white hover:bg-rose-700"
                        : "bg-teal-700 text-white hover:bg-teal-800"
                    }`}
                  >
                    <ShieldOff className="h-4 w-4" />
                    {grant.status === "active" ? "Revoke All Access" : "Restore Consent"}
                  </button>
                </div>

                <div className="mt-3 flex flex-wrap gap-4 text-sm">
                  {(
                    [
                      ["can_view_adherence", "View Adherence"],
                      ["can_receive_alerts", "Receive Alerts"],
                      ["can_verify_rx", "Assist Rx Verify"],
                      ["can_view_documents", "View Raw Documents"],
                    ] as const
                  ).map(([field, label]) => (
                    <label key={field} className="inline-flex items-center gap-2 font-medium">
                      <input
                        type="checkbox"
                        checked={grant[field]}
                        disabled={grant.status !== "active"}
                        onChange={(e) =>
                          onUpdateConsent(grant.membership_id, { [field]: e.target.checked })
                        }
                        className="h-4 w-4 accent-teal-700"
                      />
                      {label}
                    </label>
                  ))}
                </div>
              </div>
            ))}
          </div>
          )}
        </section>
      )}

      {/* Family Moments, Stories, 1-Min Song/Video & Friendly Reunion Reminders */}
      {selectedMember && (
        <section className="rounded-3xl border border-amber-200 bg-gradient-to-br from-amber-50/60 via-white to-rose-50/40 p-6 shadow-sm">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <div className="flex items-center gap-2">
                <CalendarHeart className="h-5 w-5 text-amber-700" />
                <h3 className="text-lg font-bold text-slate-900">
                  Family Moments, Stories &amp; Reunion Reminders
                </h3>
              </div>
              <p className="mt-1 text-sm text-slate-600">
                Keep families close — share how today went, write a short story about your kids, or send a 1-minute song/video gesture.
              </p>
            </div>
            <button
              type="button"
              onClick={() => setPromptIdx((i) => i + 1)}
              className="inline-flex min-h-[34px] items-center gap-1 rounded-xl border border-amber-300 bg-white px-3 text-xs font-bold text-amber-900 hover:bg-amber-50"
            >
              <RefreshCw className="h-3.5 w-3.5" /> New Prompt
            </button>
          </div>

          <div className="mt-3 rounded-2xl border border-amber-200 bg-amber-50 px-4 py-2.5 text-xs font-semibold text-amber-950">
            💬 Prompt: {activePrompt}
          </div>

          <form
            onSubmit={async (e) => {
              e.preventDefault();
              if (postingMoment) return;
              setPostingMoment(true);
              setMomentNotice(null);
              try {
                const err = await onCreateMoment({
                  care_profile_id: selectedMember.care_profile_id,
                  mood,
                  prompt_text: activePrompt,
                  story_text: storyText.trim(),
                  song_or_memory_title: songTitle.trim(),
                  reunion_schedule: reunionSchedule.trim(),
                  media_file: momentMediaFile || undefined,
                  media_filename: momentMediaName || undefined,
                });
                if (err) {
                  setMomentNotice(err);
                } else {
                  setStoryText("");
                  setSongTitle("");
                  setMomentMediaFile(null);
                  setMomentMediaName("");
                  setMomentNotice("Shared! Your family members in CareCircle can see, listen & reply.");
                }
              } finally {
                setPostingMoment(false);
              }
            }}
            className="mt-4 space-y-3"
          >
            <div className="flex flex-wrap gap-2">
              {(
                [
                  ["happy", "😊 Happy Day"],
                  ["grateful", "🙏 Grateful"],
                  ["missing_family", "💛 Missing Family"],
                  ["calm", "🌸 Peaceful"],
                ] as const
              ).map(([id, label]) => (
                <button
                  key={id}
                  type="button"
                  onClick={() => setMood(id)}
                  className={`rounded-xl px-3 py-1.5 text-xs font-bold transition ${
                    mood === id
                      ? "bg-amber-600 text-white shadow-2xs"
                      : "border border-slate-300 bg-white text-slate-700 hover:bg-amber-50"
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>

            <textarea
              rows={3}
              value={storyText}
              onChange={(e) => setStoryText(e.target.value)}
              placeholder="Write a short memory about your kids, today's happy moment, or how you're feeling..."
              className="w-full rounded-2xl border border-slate-300 bg-white px-3.5 py-2.5 text-sm text-slate-900 placeholder:text-slate-400"
            />

            <div className="grid gap-2.5 sm:grid-cols-2">
              <input
                type="text"
                value={songTitle}
                onChange={(e) => setSongTitle(e.target.value)}
                placeholder="Song, bhajan, or memory title (optional)"
                className="rounded-xl border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900"
              />
              <div className="flex flex-wrap items-center gap-1.5">
                {recordingMode ? (
                  <button
                    type="button"
                    onClick={stopMomentRecording}
                    className="inline-flex min-h-[36px] items-center gap-1.5 rounded-xl bg-rose-600 px-3 text-xs font-bold text-white"
                  >
                    <Square className="h-3.5 w-3.5" /> Stop ({recordingSec}s / 60s)
                  </button>
                ) : (
                  <>
                    <button
                      type="button"
                      onClick={() => void startMomentRecording("audio")}
                      className="inline-flex min-h-[36px] items-center gap-1 rounded-xl border border-slate-300 bg-white px-2.5 text-xs font-bold text-slate-800 hover:bg-slate-100"
                    >
                      <Mic className="h-3.5 w-3.5 text-amber-700" /> 1-Min Song/Voice
                    </button>
                    <button
                      type="button"
                      onClick={() => void startMomentRecording("video")}
                      className="inline-flex min-h-[36px] items-center gap-1 rounded-xl border border-slate-300 bg-white px-2.5 text-xs font-bold text-slate-800 hover:bg-slate-100"
                    >
                      <Video className="h-3.5 w-3.5 text-rose-600" /> 1-Min Video
                    </button>
                    <label className="inline-flex min-h-[36px] cursor-pointer items-center gap-1 rounded-xl border border-slate-300 bg-white px-2.5 text-xs font-bold text-slate-800 hover:bg-slate-100">
                      Attach Clip
                      <input
                        type="file"
                        accept="audio/*,video/*"
                        className="hidden"
                        onChange={(e) => {
                          const f = e.target.files?.[0];
                          if (f) {
                            setMomentMediaFile(f);
                            setMomentMediaName(f.name);
                          }
                          e.target.value = "";
                        }}
                      />
                    </label>
                  </>
                )}
              </div>
            </div>

            {momentMediaName && (
              <p className="text-xs font-semibold text-teal-800">
                ✓ Clip ready to share: {momentMediaName}{" "}
                <button
                  type="button"
                  onClick={() => {
                    setMomentMediaFile(null);
                    setMomentMediaName("");
                  }}
                  className="ml-2 text-rose-700 underline"
                >
                  Remove
                </button>
              </p>
            )}

            <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
              <button
                type="submit"
                disabled={postingMoment || (!storyText.trim() && !songTitle.trim() && !momentMediaFile)}
                className="inline-flex min-h-[42px] items-center gap-1.5 rounded-xl bg-amber-600 px-4 text-sm font-extrabold text-white hover:bg-amber-700 disabled:opacity-50"
              >
                <Sparkles className="h-4 w-4" />
                {postingMoment ? "Sharing..." : "Share Moment with Family"}
              </button>
              {momentNotice && (
                <p className="text-xs font-semibold text-teal-800">{momentNotice}</p>
              )}
            </div>
          </form>

          {/* Friendly Family Reunion Reminder Bar */}
          <div className="mt-5 rounded-2xl border border-amber-200/80 bg-white p-3.5">
            <p className="text-xs font-extrabold text-slate-900">
              📞 Friendly Family Reunion / Catch-Up Reminder
            </p>
            <div className="mt-2 flex flex-col gap-2 sm:flex-row">
              <input
                type="text"
                value={reunionSchedule}
                onChange={(e) => setReunionSchedule(e.target.value)}
                placeholder="e.g. Every Sunday 07:00 PM — Family Video / Chai Call"
                className="min-w-0 flex-1 rounded-xl border border-slate-300 px-3 py-2 text-xs"
              />
              <input
                type="text"
                value={reunionNote}
                onChange={(e) => setReunionNote(e.target.value)}
                placeholder="Optional note (e.g. Missing you kids!)"
                className="min-w-0 flex-1 rounded-xl border border-slate-300 px-3 py-2 text-xs"
              />
              <button
                type="button"
                disabled={nudgeBusy}
                onClick={async () => {
                  setNudgeBusy(true);
                  try {
                    const res = await onSendReunionNudge({
                      care_profile_id: selectedMember.care_profile_id,
                      reunion_schedule: reunionSchedule,
                      custom_note: reunionNote,
                    });
                    if (res.ok) setNudgeResult(res);
                  } finally {
                    setNudgeBusy(false);
                  }
                }}
                className="min-h-[38px] shrink-0 rounded-xl bg-teal-700 px-3.5 text-xs font-bold text-white hover:bg-teal-800 disabled:opacity-50"
              >
                {nudgeBusy ? "Sending..." : "Save & Nudge Family"}
              </button>
            </div>
            {nudgeResult && (
              <div className="mt-2.5 flex flex-wrap items-center gap-2 text-xs text-teal-900">
                <span className="font-semibold">
                  ✓ Reunion reminder saved
                  {nudgeResult.telegramNotified
                    ? ` & pinged ${nudgeResult.telegramNotified} Bot member(s)!`
                    : "!"}
                </span>
                {nudgeResult.whatsappUrl && (
                  <a
                    href={nudgeResult.whatsappUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-2.5 py-1 font-bold text-white hover:bg-emerald-700"
                  >
                    <MessageCircle className="h-3 w-3" /> Send WhatsApp
                  </a>
                )}
                {nudgeResult.telegramShareUrl && (
                  <a
                    href={nudgeResult.telegramShareUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-1 rounded-lg bg-sky-600 px-2.5 py-1 font-bold text-white hover:bg-sky-700"
                  >
                    <Send className="h-3 w-3" /> Telegram Bot
                  </a>
                )}
                {nudgeResult.smsUrl && (
                  <a
                    href={nudgeResult.smsUrl}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-300 px-2.5 py-1 font-bold hover:bg-slate-100"
                  >
                    SMS
                  </a>
                )}
                {nudgeResult.telUrl && (
                  <a
                    href={nudgeResult.telUrl}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-300 px-2.5 py-1 font-bold hover:bg-slate-100"
                  >
                    <PhoneCall className="h-3 w-3" /> Call
                  </a>
                )}
                {nudgeResult.mailtoUrl && (
                  <a
                    href={nudgeResult.mailtoUrl}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-300 px-2.5 py-1 font-bold hover:bg-slate-100"
                  >
                    <Mail className="h-3 w-3" /> Send by Email
                  </a>
                )}
                {nudgeResult.shareText && (
                  <button
                    type="button"
                    onClick={() => navigator.clipboard?.writeText(nudgeResult.shareText || "")}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-300 px-2.5 py-1 font-bold hover:bg-slate-100"
                  >
                    <Copy className="h-3 w-3" /> Copy Nudge
                  </button>
                )}
              </div>
            )}
          </div>

          {/* Shared Moments Feed */}
          {momentsData && momentsData.moments.length > 0 && (
            <div className="mt-4 space-y-3">
              {momentsData.moments.map((m) => (
                <div key={m.id} className="rounded-2xl border border-slate-200 bg-white p-4">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div>
                      <p className="text-sm font-bold text-slate-900">
                        {m.author_name}{" "}
                        <span className="ml-1.5 rounded-full bg-amber-100 px-2 py-0.5 text-[11px] font-bold text-amber-900">
                          {m.mood.replace("_", " ")}
                        </span>
                      </p>
                      {m.song_or_memory_title && (
                        <p className="mt-0.5 text-xs font-semibold text-teal-800">
                          🎵 {m.song_or_memory_title}
                        </p>
                      )}
                    </div>
                    {(m.author_user_id === actorUserId || selectedMember.is_owner) && (
                      <button
                        type="button"
                        onClick={() => void onDeleteMoment(m.id)}
                        className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-xs font-semibold text-rose-700 hover:bg-rose-50"
                      >
                        <Trash2 className="h-3.5 w-3.5" /> Delete
                      </button>
                    )}
                  </div>

                  {m.story_text && (
                    <p className="mt-2 whitespace-pre-wrap text-sm text-slate-800">{m.story_text}</p>
                  )}

                  {m.has_media && m.media_kind === "audio" && (
                    <audio
                      controls
                      src={`/api/v1/family/moments/${m.id}/media?actor_user_id=${encodeURIComponent(actorUserId)}`}
                      className="mt-2.5 w-full"
                    />
                  )}
                  {m.has_media && m.media_kind === "video" && (
                    <video
                      controls
                      src={`/api/v1/family/moments/${m.id}/media?actor_user_id=${encodeURIComponent(actorUserId)}`}
                      className="mt-2.5 max-h-64 w-full rounded-xl bg-black"
                    />
                  )}

                  {m.reactions.length > 0 && (
                    <div className="mt-3 space-y-1 border-t border-slate-100 pt-2">
                      {m.reactions.map((r) => (
                        <p key={r.id} className="text-xs text-slate-700">
                          <strong className="text-slate-900">{r.author_name}:</strong> {r.message}
                        </p>
                      ))}
                    </div>
                  )}

                  <div className="mt-3 flex flex-wrap items-center gap-1.5">
                    {["❤️ Love you!", "📞 Calling soon!", "😊 Made my day!"].map((quick) => (
                      <button
                        key={quick}
                        type="button"
                        onClick={() => void onReactMoment(m.id, quick)}
                        className="inline-flex items-center gap-1 rounded-xl border border-rose-200 bg-rose-50 px-2.5 py-1 text-[11px] font-bold text-rose-900 hover:bg-rose-100"
                      >
                        <Heart className="h-3 w-3" /> {quick}
                      </button>
                    ))}
                    <input
                      type="text"
                      value={replyDrafts[m.id] || ""}
                      onChange={(e) =>
                        setReplyDrafts((prev) => ({ ...prev, [m.id]: e.target.value }))
                      }
                      placeholder="Write a warm reply..."
                      className="min-w-0 flex-1 rounded-xl border border-slate-300 px-2.5 py-1 text-xs"
                    />
                    <button
                      type="button"
                      disabled={!(replyDrafts[m.id] || "").trim()}
                      onClick={async () => {
                        const text = (replyDrafts[m.id] || "").trim();
                        if (!text) return;
                        await onReactMoment(m.id, text);
                        setReplyDrafts((prev) => ({ ...prev, [m.id]: "" }));
                      }}
                      className="inline-flex items-center gap-1 rounded-xl bg-teal-700 px-2.5 py-1 text-xs font-bold text-white disabled:opacity-40"
                    >
                      <Send className="h-3 w-3" /> Reply
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>
      )}

      {/* Daily Shared Topic, Joke & Family Brain Booster Competition */}
      {selectedMember && dailyConnect && (
        <section className="rounded-3xl border border-indigo-200 bg-gradient-to-br from-indigo-50/60 via-white to-sky-50/50 p-6 shadow-sm">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <div className="flex items-center gap-2">
                <Brain className="h-5 w-5 text-indigo-700" />
                <h3 className="text-lg font-bold text-slate-900">
                  Daily Brain Booster, Joke &amp; Shared Family Topic
                </h3>
              </div>
              <p className="mt-1 text-sm text-slate-600">
                Same daily tidbit, smile, and brain quiz seen on both Telegram Bot &amp; CareCircle — react and compete together!
              </p>
            </div>
            {dailyConnect.leaderboard.length > 0 && (
              <div className="inline-flex items-center gap-2 rounded-2xl border border-amber-300 bg-amber-50 px-3 py-1.5 text-xs font-extrabold text-amber-950">
                <Trophy className="h-4 w-4 text-amber-600" />
                {dailyConnect.leaderboard
                  .slice(0, 3)
                  .map((r, i) => `${i === 0 ? "🥇" : "🏅"} ${r.name}: ${r.points} pts`)
                  .join(" • ")}
              </div>
            )}
          </div>

          <div className="mt-4 grid gap-4 md:grid-cols-2">
            {/* Shared Positive World Tidbit */}
            <div className="rounded-2xl border border-indigo-100 bg-white p-4">
              <p className="flex items-center gap-1.5 text-xs font-extrabold uppercase tracking-wider text-indigo-800">
                <Newspaper className="h-4 w-4" /> Today&apos;s Common Topic • {dailyConnect.tidbit.topic}
              </p>
              <p className="mt-1.5 text-sm font-bold text-slate-900">
                {language === "en" ? dailyConnect.tidbit.title_en : dailyConnect.tidbit.title_hi}
              </p>
              <p className="mt-1 text-xs leading-relaxed text-slate-700">
                {language === "en" ? dailyConnect.tidbit.summary_en : dailyConnect.tidbit.summary_hi}
              </p>
              {onReactDailyConnect && (
                <div className="mt-3 flex gap-1.5">
                  <input
                    type="text"
                    value={tidbitNote}
                    onChange={(e) => setTidbitNote(e.target.value)}
                    placeholder="Share your thought on this topic..."
                    className="min-w-0 flex-1 rounded-xl border border-slate-300 px-2.5 py-1.5 text-xs"
                  />
                  <button
                    type="button"
                    disabled={!tidbitNote.trim()}
                    onClick={async () => {
                      await onReactDailyConnect(selectedMember.care_profile_id, "tidbit", tidbitNote.trim());
                      setTidbitNote("");
                    }}
                    className="rounded-xl bg-indigo-700 px-3 text-xs font-bold text-white disabled:opacity-40"
                  >
                    Talk
                  </button>
                </div>
              )}
            </div>

            {/* Daily Family Joke */}
            <div className="rounded-2xl border border-amber-100 bg-white p-4">
              <p className="flex items-center gap-1.5 text-xs font-extrabold uppercase tracking-wider text-amber-800">
                <Smile className="h-4 w-4" /> Daily Smile • हँसी का डोज़
              </p>
              <p className="mt-1.5 text-xs leading-relaxed text-slate-800 sm:text-sm">
                {language === "en" ? dailyConnect.joke.joke_en : dailyConnect.joke.joke_hi}
              </p>
              {onReactDailyConnect && (
                <div className="mt-3 flex flex-wrap gap-1.5">
                  <button
                    type="button"
                    onClick={() => void onReactDailyConnect(selectedMember.care_profile_id, "joke", "😂 Loved this joke!")}
                    className="rounded-xl border border-amber-300 bg-amber-50 px-3 py-1 text-xs font-bold text-amber-950 hover:bg-amber-100"
                  >
                    😂 मज़ेदार! (Haha!)
                  </button>
                  <button
                    type="button"
                    onClick={() => void onReactDailyConnect(selectedMember.care_profile_id, "tidbit", "☕ Let's talk about this tonight!")}
                    className="rounded-xl border border-indigo-200 bg-indigo-50 px-3 py-1 text-xs font-bold text-indigo-900 hover:bg-indigo-100"
                  >
                    ☕ Talk tonight!
                  </button>
                </div>
              )}
            </div>
          </div>

          {dailyConnect.reactions.length > 0 && (
            <div className="mt-3 flex flex-wrap gap-2">
              {dailyConnect.reactions.slice(-5).map((r) => (
                <span key={r.id} className="rounded-xl border border-indigo-100 bg-white px-2.5 py-1 text-xs text-slate-700">
                  <strong>{r.author_name}:</strong> {r.note}
                </span>
              ))}
            </div>
          )}

          {/* 3-Puzzle Daily Brain Game */}
          <div className="mt-4 grid gap-3 md:grid-cols-3">
            {dailyConnect.puzzles.map((p) => (
              <div key={p.id} className="rounded-2xl border border-indigo-100 bg-white p-3.5">
                <p className="text-xs font-bold text-slate-900">
                  {language === "en" ? p.question_en : p.question_hi}
                </p>
                <div className="mt-2.5 flex flex-col gap-1.5">
                  {p.options.map((opt, idx) => (
                    <button
                      key={opt}
                      type="button"
                      onClick={async () => {
                        if (!onAnswerBrainPuzzle) return;
                        const res = await onAnswerBrainPuzzle(selectedMember.care_profile_id, p.id, idx);
                        if (res) {
                          setQuizFeedback((prev) => ({
                            ...prev,
                            [p.id]: res.correct
                              ? `✓ Correct! +${res.awarded_points} pts (Total: ${res.total_points})`
                              : `Good try! Total: ${res.total_points} pts`,
                          }));
                        }
                      }}
                      className="rounded-xl border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-left text-xs font-semibold text-slate-800 hover:border-indigo-400 hover:bg-indigo-50"
                    >
                      {opt}
                    </button>
                  ))}
                </div>
                {quizFeedback[p.id] && (
                  <p className="mt-2 text-[11px] font-bold text-teal-800">{quizFeedback[p.id]}</p>
                )}
              </div>
            ))}
          </div>
        </section>
      )}

      {/* CareMemory Provenance Timeline */}
      {timeline && (
        <section className="rounded-3xl border border-slate-200 bg-white p-6 shadow-sm">
          <div className="flex items-center gap-2">
            <FileClock className="h-5 w-5 text-teal-700" />
            <h3 className="text-lg font-bold text-slate-900">
              CareMemory — Longitudinal Record & Provenance
            </h3>
          </div>
          <div className="mt-4 space-y-2.5">
            {timeline.events.map((ev) => (
              <div
                key={ev.id}
                className="flex flex-col justify-between gap-2 rounded-xl border border-slate-200 p-3 sm:flex-row sm:items-center"
              >
                <div>
                  <p className="font-semibold text-slate-900">{ev.title}</p>
                  <p className="text-sm text-slate-600">{ev.summary}</p>
                </div>
                <span className="shrink-0 rounded-full bg-slate-100 px-3 py-1 text-xs font-semibold text-slate-700">
                  {ev.provenance}
                </span>
              </div>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
