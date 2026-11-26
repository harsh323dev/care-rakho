"use client";

import { useState } from "react";
import { AlertTriangle, CheckCircle2, FileUp, Phone, ShieldAlert, Sparkles } from "lucide-react";
import type { AppLanguage, PrescriptionItem, PrescriptionRegimen } from "@/lib/types";

interface MedsTabProps {
  language: AppLanguage;
  prescriptions: PrescriptionItem[];
  canVerifyRx: boolean;
  onUploadFile: (file: File) => Promise<string | null>;
  onLoadSample: (scenario: "allergy_conflict" | "duplicate_paracetamol") => Promise<void>;
  onVerifyPrescription: (
    rx: PrescriptionItem,
    editedRegimens: Array<{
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
  ) => Promise<{ ok: boolean; error?: string }>;
}

export function MedsTab({
  language,
  prescriptions,
  canVerifyRx,
  onUploadFile,
  onLoadSample,
  onVerifyPrescription,
}: MedsTabProps) {
  const [uploadNotice, setUploadNotice] = useState<string | null>(null);
  const [verifyFeedback, setVerifyFeedback] = useState<Record<string, string>>({});
  const [draftEdits, setDraftEdits] = useState<
    Record<
      string,
      {
        duration_days: string;
        include: boolean;
        confirmed_accurate: boolean;
      }
    >
  >({});

  function getEditState(reg: PrescriptionRegimen) {
    return (
      draftEdits[reg.id] ?? {
        duration_days: reg.duration_days ? String(reg.duration_days) : "",
        include: true,
        confirmed_accurate: reg.confidence_status === "high",
      }
    );
  }

  function updateEditState(
    reg: PrescriptionRegimen,
    patch: Partial<{ duration_days: string; include: boolean; confirmed_accurate: boolean }>
  ) {
    const current = getEditState(reg);
    setDraftEdits((prev) => ({
      ...prev,
      [reg.id]: { ...current, ...patch },
    }));
  }

  async function handleFileChange(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    const notice = await onUploadFile(file);
    setUploadNotice(notice || "Prescription uploaded and queued for verification.");
    e.target.value = "";
  }

  return (
    <div className="space-y-6">
      {/* Upload & Sample Loader */}
      <section className="rounded-3xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-center">
          <div>
            <h2 className="text-xl font-bold text-slate-900">CareRx — Prescriptions & Safety</h2>
            <p className="text-sm text-slate-600">
              Original documents are preserved. Uncertain extractions stay locked until verified.
            </p>
          </div>
          {canVerifyRx && (
            <label className="inline-flex min-h-[48px] cursor-pointer items-center gap-2 rounded-2xl bg-teal-700 px-5 font-semibold text-white hover:bg-teal-800">
              <FileUp className="h-5 w-5" /> Upload Rx (Image / PDF)
              <input
                type="file"
                accept="image/*,.pdf"
                onChange={handleFileChange}
                className="hidden"
              />
            </label>
          )}
        </div>

        {canVerifyRx && (
          <div className="mt-4 flex flex-wrap items-center gap-2">
            <span className="text-sm font-semibold text-slate-600">
              Test CareSafe Scenarios:
            </span>
            <button
              type="button"
              onClick={() => onLoadSample("allergy_conflict")}
              className="inline-flex min-h-[42px] items-center gap-1.5 rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2 text-sm font-semibold text-rose-900 hover:bg-rose-100"
            >
              <Sparkles className="h-4 w-4" /> Sample Rx: Penicillin Allergy Conflict
            </button>
            <button
              type="button"
              onClick={() => onLoadSample("duplicate_paracetamol")}
              className="inline-flex min-h-[42px] items-center gap-1.5 rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-2 text-sm font-semibold text-amber-900 hover:bg-amber-100"
            >
              <Sparkles className="h-4 w-4" /> Sample Rx: Duplicate Paracetamol
            </button>
          </div>
        )}

        {uploadNotice && (
          <div className="mt-4 rounded-2xl border border-amber-300 bg-amber-50 p-4 text-sm text-amber-950">
            {uploadNotice}
          </div>
        )}
      </section>

      {/* Prescriptions List */}
      <div className="space-y-4">
        {prescriptions.map((rx) => {
          const isPending = rx.verification_status === "pending_verification";
          return (
            <section
              key={rx.id}
              className={`rounded-3xl border bg-white p-6 shadow-sm ${
                isPending ? "border-amber-300" : "border-slate-200"
              }`}
            >
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-lg font-bold text-slate-900">{rx.reference_code}</span>
                    {isPending ? (
                      <span className="rounded-full bg-amber-100 px-3 py-1 text-xs font-bold uppercase text-amber-900">
                        Pending Verification
                      </span>
                    ) : (
                      <span className="inline-flex items-center gap-1 rounded-full bg-emerald-100 px-3 py-1 text-xs font-bold uppercase text-emerald-800">
                        <CheckCircle2 className="h-3.5 w-3.5" /> Verified Active
                      </span>
                    )}
                  </div>
                  <p className="mt-1 text-base font-medium text-slate-800">
                    {rx.doctor_name} • {rx.clinic_name}
                  </p>
                  {rx.clinic_phone && (
                    <a
                      href={`tel:${rx.clinic_phone}`}
                      className="mt-1 inline-flex items-center gap-1.5 text-sm font-semibold text-teal-700 hover:underline"
                    >
                      <Phone className="h-4 w-4" /> {rx.clinic_phone}
                    </a>
                  )}
                </div>
                <span className="text-xs text-slate-500">Source: {rx.extraction_source}</span>
              </div>

              {/* Pre-verification CareSafe Warnings */}
              {rx.safety_preview.length > 0 && (
                <div className="mt-4 space-y-2">
                  {rx.safety_preview.map((finding, idx) => (
                    <div
                      key={`${rx.id}-preview-${idx}`}
                      className={`rounded-2xl border p-4 ${
                        finding.severity === "urgent"
                          ? "border-rose-300 bg-rose-50 text-rose-950"
                          : "border-amber-300 bg-amber-50 text-amber-950"
                      }`}
                    >
                      <div className="flex items-center gap-2 font-bold">
                        <ShieldAlert className="h-5 w-5" /> {finding.title}
                      </div>
                      <p className="mt-1 text-sm">
                        {language === "en" ? finding.message_en : finding.message_hi}
                      </p>
                      <p className="mt-1 text-xs opacity-75">Source: {finding.source_citation}</p>
                    </div>
                  ))}
                </div>
              )}

              {/* Regimen Rows */}
              <div className="mt-4 space-y-3">
                {rx.regimens.map((reg) => {
                  const edit = getEditState(reg);
                  const isUncertain = reg.confidence_status === "uncertain";
                  return (
                    <div
                      key={reg.id}
                      className={`rounded-2xl border p-4 ${
                        isPending && isUncertain
                          ? "border-amber-300 bg-amber-50/50"
                          : "border-slate-200 bg-slate-50/50"
                      }`}
                    >
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div>
                          <h3 className="text-lg font-bold text-slate-900">
                            {reg.brand_name}{" "}
                            <span className="text-sm font-normal text-slate-600">
                              ({reg.salts.join(" + ")})
                            </span>
                          </h3>
                          <p className="text-sm text-slate-700">
                            {language === "en" ? reg.purpose_en : reg.purpose_hi}
                          </p>
                          <p className="mt-1 text-xs text-slate-600">
                            Course:{" "}
                            <strong>
                              {reg.course_type === "as_needed_sos"
                                ? "As Needed (SOS — no fixed total)"
                                : `${reg.course_type.replace("_", " ")} • ${reg.schedule_slots.join(", ")}`}
                            </strong>{" "}
                            • {reg.timing_instruction}
                            {reg.calculated_total_units && (
                              <> • Qty: {reg.calculated_total_units} units</>
                            )}
                          </p>
                          {reg.jan_aushadhi_note && (
                            <p className="mt-1 text-xs font-medium text-teal-800">
                              💡 {reg.jan_aushadhi_note}
                            </p>
                          )}
                        </div>

                        {isPending && isUncertain && (
                          <span className="inline-flex items-center gap-1 rounded-full bg-amber-200 px-3 py-1 text-xs font-bold text-amber-950">
                            <AlertTriangle className="h-3.5 w-3.5" /> Review:{" "}
                            {reg.uncertain_fields.join(", ")}
                          </span>
                        )}
                      </div>

                      {isPending && canVerifyRx && (
                        <div className="mt-3 flex flex-wrap items-center gap-4 border-t border-slate-200 pt-3 text-sm">
                          <label className="inline-flex items-center gap-2 font-medium text-slate-800">
                            <input
                              type="checkbox"
                              checked={edit.include}
                              onChange={(e) =>
                                updateEditState(reg, { include: e.target.checked })
                              }
                              className="h-5 w-5 accent-teal-700"
                            />
                            Include in schedule
                          </label>

                          {reg.course_type !== "as_needed_sos" && (
                            <label className="inline-flex items-center gap-2 font-medium text-slate-800">
                              Days:
                              <input
                                type="number"
                                min={1}
                                value={edit.duration_days}
                                onChange={(e) =>
                                  updateEditState(reg, { duration_days: e.target.value })
                                }
                                placeholder="e.g. 5"
                                className="w-20 rounded-lg border border-slate-300 bg-white px-2.5 py-1.5"
                              />
                            </label>
                          )}

                          <label className="inline-flex items-center gap-2 font-medium text-slate-800">
                            <input
                              type="checkbox"
                              checked={edit.confirmed_accurate}
                              onChange={(e) =>
                                updateEditState(reg, {
                                  confirmed_accurate: e.target.checked,
                                })
                              }
                              className="h-5 w-5 accent-teal-700"
                            />
                            Confirmed accurate against original Rx
                          </label>
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>

              {isPending && canVerifyRx && rx.regimens.length > 0 && (
                <div className="mt-4 flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
                  <button
                    type="button"
                    onClick={async () => {
                      const payload = rx.regimens.map((reg) => {
                        const edit = getEditState(reg);
                        const days = parseInt(edit.duration_days, 10);
                        return {
                          regimen_id: reg.id,
                          brand_name: reg.brand_name,
                          strength: reg.strength,
                          course_type: reg.course_type,
                          schedule_slots: reg.schedule_slots,
                          timing_instruction: reg.timing_instruction,
                          duration_days: Number.isNaN(days) ? null : days,
                          include: edit.include,
                          confirmed_accurate: edit.confirmed_accurate,
                        };
                      });
                      const res = await onVerifyPrescription(rx, payload);
                      setVerifyFeedback((prev) => ({
                        ...prev,
                        [rx.id]: res.ok
                          ? "Verified and activated cleanly!"
                          : res.error || "Verification blocked.",
                      }));
                    }}
                    className="min-h-[48px] rounded-2xl bg-teal-700 px-6 font-bold text-white hover:bg-teal-800"
                  >
                    ✓ Verify & Activate Schedule
                  </button>
                  {verifyFeedback[rx.id] && (
                    <p className="text-sm font-semibold text-rose-800">
                      {verifyFeedback[rx.id]}
                    </p>
                  )}
                </div>
              )}
            </section>
          );
        })}
      </div>
    </div>
  );
}
