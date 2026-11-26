"use client";

import { Check, FileClock, ShieldCheck, ShieldOff, Users } from "lucide-react";
import type {
  AppLanguage,
  CaregiverGrant,
  FamilyMemberCard,
  TimelineResponse,
} from "@/lib/types";

interface FamilyTabProps {
  language: AppLanguage;
  members: FamilyMemberCard[];
  selectedProfileId: string;
  timeline: TimelineResponse | null;
  onSelectProfile: (profileId: string) => void;
  onAcknowledgeAlert: (alertId: string) => Promise<void>;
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
  onUpdateConsent,
}: FamilyTabProps) {
  const selectedMember =
    members.find((m) => m.care_profile_id === selectedProfileId) ?? members[0] ?? null;

  return (
    <div className="space-y-6">
      {/* Multi-Patient Family Overview */}
      <section className="rounded-3xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex items-center gap-2">
          <Users className="h-6 w-6 text-teal-700" />
          <h2 className="text-xl font-bold text-slate-900">
            CareCircle — Family Health Overview
          </h2>
        </div>
        <p className="mt-1 text-sm text-slate-600">
          Every member manages their own health and can hold consent-scoped caregiver visibility.
        </p>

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

      {/* Owner Privacy & Revocable Consent Controls */}
      {selectedMember && selectedMember.is_owner && selectedMember.caregiver_grants.length > 0 && (
        <section className="rounded-3xl border border-teal-200 bg-white p-6 shadow-sm">
          <div className="flex items-center gap-2">
            <ShieldCheck className="h-5 w-5 text-teal-700" />
            <h3 className="text-lg font-bold text-slate-900">
              Privacy & Revocable Caregiver Consent
            </h3>
          </div>
          <p className="mt-1 text-sm text-slate-600">
            Revoking access takes effect immediately across all caregiver endpoints.
          </p>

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
