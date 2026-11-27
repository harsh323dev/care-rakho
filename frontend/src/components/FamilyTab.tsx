"use client";

import { useState } from "react";
import { Check, ClipboardCopy, Copy, FileClock, Mail, ShieldCheck, ShieldOff, UserPlus, Users } from "lucide-react";
import type {
  AppLanguage,
  CaregiverGrant,
  FamilyMemberCard,
  TimelineResponse,
} from "@/lib/types";

interface InviteResultState {
  ok: boolean;
  message: string;
  emailSent?: boolean;
  mailtoUrl?: string;
  inviteText?: string;
}

interface FamilyTabProps {
  language: AppLanguage;
  members: FamilyMemberCard[];
  selectedProfileId: string;
  timeline: TimelineResponse | null;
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
}

export function FamilyTab({
  language,
  members,
  selectedProfileId,
  timeline,
  onSelectProfile,
  onAcknowledgeAlert,
  onAddMember,
  onAddAllergy,
  onInviteCaregiver,
  onUpdateConsent,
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
                placeholder="Caregiver Gmail / email or handle"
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
              {inviteResult.ok && !inviteResult.emailSent && (
                <div className="mt-2.5 flex flex-wrap gap-2">
                  {inviteResult.mailtoUrl && (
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
