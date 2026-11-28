"use client";

import { useState } from "react";
import {
  AlertTriangle,
  Bell,
  BellRing,
  Check,
  CheckCircle2,
  Clock,
  FileUp,
  Pencil,
  Phone,
  PlusCircle,
  Search,
  ShieldAlert,
  Trash2,
  X,
} from "lucide-react";
import type {
  AppLanguage,
  OcrTrainingStats,
  PrescriptionItem,
  PrescriptionRegimen,
} from "@/lib/types";

interface RegimenPatchPayload {
  brand_name: string;
  strength: string;
  course_type: "fixed_duration" | "ongoing" | "as_needed_sos";
  schedule_slots: string[];
  timing_instruction: string;
  duration_days: number | null;
  reminder_time?: string;
}

interface MedsTabProps {
  language: AppLanguage;
  prescriptions: PrescriptionItem[];
  canVerifyRx: boolean;
  isFirstRun?: boolean;
  notificationsEnabled?: boolean;
  ocrStats?: OcrTrainingStats | null;
  rxVisionLabel?: string;
  careProfileId?: string;
  actorUserId?: string;
  onEnableNotifications?: () => Promise<void>;
  onUploadFile: (file: File) => Promise<string | null>;
  onCreateManualRx: (
    payload: { doctor_name: string } & RegimenPatchPayload
  ) => Promise<string | null>;
  onUpdateRegimen?: (regimenId: string, payload: RegimenPatchPayload) => Promise<string | null>;
  onDeleteRegimen?: (regimenId: string) => Promise<string | null>;
  onDeletePrescription?: (prescriptionId: string) => Promise<string | null>;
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
      reminder_time?: string;
      include: boolean;
      confirmed_accurate: boolean;
    }>
  ) => Promise<{ ok: boolean; error?: string }>;
}

const SLOT_OPTIONS = [
  { id: "morning", label: "Morning (Subah)" },
  { id: "afternoon", label: "Afternoon (Dopahar)" },
  { id: "night", label: "Night (Raat)" },
] as const;

function formatTime24To12(hhmm?: string): string {
  if (!hhmm || !/^\d{2}:\d{2}$/.test(hhmm)) return hhmm || "";
  const [hStr, mStr] = hhmm.split(":");
  const hh = parseInt(hStr, 10);
  const ampm = hh < 12 ? "AM" : "PM";
  const h12 = hh % 12 || 12;
  return `${String(h12).padStart(2, "0")}:${mStr} ${ampm}`;
}

export function MedsTab({
  language,
  prescriptions,
  canVerifyRx,
  isFirstRun = false,
  notificationsEnabled = false,
  ocrStats = null,
  rxVisionLabel = "",
  careProfileId = "",
  actorUserId = "",
  onEnableNotifications,
  onUploadFile,
  onCreateManualRx,
  onUpdateRegimen,
  onDeleteRegimen,
  onDeletePrescription,
  onVerifyPrescription,
}: MedsTabProps) {
  const [uploadNotice, setUploadNotice] = useState<string | null>(null);
  const [uploadingRx, setUploadingRx] = useState(false);
  const [showManualForm, setShowManualForm] = useState(false);
  const [manualDoctor, setManualDoctor] = useState("");
  const [manualBrand, setManualBrand] = useState("");
  const [manualStrength, setManualStrength] = useState("");
  const [manualCourse, setManualCourse] = useState<"fixed_duration" | "ongoing" | "as_needed_sos">(
    "fixed_duration"
  );
  const [manualSlots, setManualSlots] = useState<string[]>(["morning"]);
  const [manualTiming, setManualTiming] = useState("After food");
  const [manualDays, setManualDays] = useState("5");
  const [manualReminderTime, setManualReminderTime] = useState("08:00");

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

  // Inline edit & delete confirmation states for individual medicines and prescriptions
  const [editingRegId, setEditingRegId] = useState<string | null>(null);
  const [editBrand, setEditBrand] = useState("");
  const [editStrength, setEditStrength] = useState("");
  const [editCourse, setEditCourse] = useState<"fixed_duration" | "ongoing" | "as_needed_sos">(
    "fixed_duration"
  );
  const [editSlots, setEditSlots] = useState<string[]>(["morning"]);
  const [editTiming, setEditTiming] = useState("After food");
  const [editDays, setEditDays] = useState("5");
  const [editReminderTime, setEditReminderTime] = useState("08:00");
  const [editError, setEditError] = useState<string | null>(null);
  const [savingEdit, setSavingEdit] = useState(false);

  const [confirmDeleteRegId, setConfirmDeleteRegId] = useState<string | null>(null);
  const [confirmDeleteRxId, setConfirmDeleteRxId] = useState<string | null>(null);

  // Official PMBI Jan Aushadhi MRP Lookup
  const [pmbiQuery, setPmbiQuery] = useState("");
  const [pmbiResults, setPmbiResults] = useState<
    Array<{ code: number; name: string; unit: string; mrp: number; group: string }>
  >([]);
  const [pmbiBusy, setPmbiBusy] = useState(false);

  async function handlePmbiSearch(q: string) {
    setPmbiQuery(q);
    if (q.trim().length < 2) {
      setPmbiResults([]);
      return;
    }
    setPmbiBusy(true);
    try {
      const res = await fetch(
        `/api/v1/carerx/jan-aushadhi/search?q=${encodeURIComponent(q.trim())}&limit=6`
      );
      if (res.ok) {
        const data = await res.json();
        setPmbiResults(data.results || []);
      }
    } finally {
      setPmbiBusy(false);
    }
  }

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

  function toggleSlot(currentSlots: string[], slotId: string): string[] {
    if (currentSlots.includes(slotId)) {
      const next = currentSlots.filter((s) => s !== slotId);
      return next.length > 0 ? next : [slotId];
    }
    return [...currentSlots, slotId];
  }

  function startEditingRegimen(reg: PrescriptionRegimen) {
    setEditingRegId(reg.id);
    setEditBrand(reg.brand_name);
    setEditStrength(reg.strength || "");
    setEditCourse(reg.course_type);
    const cleanedSlots = reg.schedule_slots.filter((s) => s !== "sos");
    setEditSlots(cleanedSlots.length > 0 ? cleanedSlots : ["morning"]);
    setEditTiming(reg.timing_instruction || "After food");
    setEditDays(reg.duration_days ? String(reg.duration_days) : "5");
    setEditReminderTime(reg.reminder_time || "08:00");
    setEditError(null);
    setConfirmDeleteRegId(null);
  }

  async function handleFileChange(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file || uploadingRx) return;
    setUploadingRx(true);
    setUploadNotice("Reading prescription handwriting & matching medicines...");
    try {
      const notice = await onUploadFile(file);
      setUploadNotice(notice || "Prescription uploaded and queued below for verification.");
    } finally {
      setUploadingRx(false);
      e.target.value = "";
    }
  }

  function formatRxSource(src: string): string {
    if (!src) return "Saved Record";
    const lower = src.toLowerCase();
    if (lower.includes("telegram")) return "Telegram Upload";
    if (lower.includes("manual")) return "Added Manually";
    return "Prescription Scan";
  }

  return (
    <div className="space-y-6">
      {isFirstRun && (
        <div className="rounded-3xl border-2 border-teal-600 bg-teal-50 p-4 text-teal-950 sm:p-5">
          <p className="text-base font-extrabold sm:text-lg">
            Step 1: Add Your First Prescription Photo or Medicine
          </p>
          <p className="mt-1 text-sm text-teal-900">
            Upload a prescription photo/PDF or tap &ldquo;Add Medicine Manually&rdquo; below. Next
            time you open CareRakho, you&apos;ll land directly on your Daily Log &amp; Helpline.
          </p>
        </div>
      )}

      {/* Upload, Manual Add & Reminder Bar */}
      <section className="rounded-3xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-center">
          <div>
            <h2 className="text-xl font-bold text-slate-900">Prescriptions, Edit &amp; Reminders</h2>
            <p className="text-sm text-slate-600">
              Add, edit, or delete medicines anytime and set exact daily reminder times.
            </p>
          </div>
          {canVerifyRx && (
            <div className="flex flex-wrap gap-2">
              {onEnableNotifications && (
                <button
                  type="button"
                  onClick={() => void onEnableNotifications()}
                  className={`inline-flex min-h-[44px] items-center gap-1.5 rounded-2xl px-3.5 text-xs font-bold transition ${
                    notificationsEnabled
                      ? "bg-emerald-100 text-emerald-900 hover:bg-emerald-200"
                      : "border border-amber-300 bg-amber-50 text-amber-950 hover:bg-amber-100"
                  }`}
                >
                  {notificationsEnabled ? (
                    <>
                      <BellRing className="h-4 w-4" /> Alarms On ✓
                    </>
                  ) : (
                    <>
                      <Bell className="h-4 w-4" /> Turn On Reminders
                    </>
                  )}
                </button>
              )}
              <button
                type="button"
                onClick={() => setShowManualForm((prev) => !prev)}
                className="inline-flex min-h-[44px] items-center gap-2 rounded-2xl border border-teal-700 bg-white px-4 text-sm font-semibold text-teal-800 hover:bg-teal-50"
              >
                <PlusCircle className="h-4.5 w-4.5" /> Add Medicine Manually
              </button>
              <label
                className={`inline-flex min-h-[44px] items-center gap-2 rounded-2xl px-4 text-sm font-semibold text-white ${
                  uploadingRx
                    ? "cursor-wait bg-teal-600 opacity-80"
                    : "cursor-pointer bg-teal-700 hover:bg-teal-800"
                }`}
              >
                <FileUp className="h-4.5 w-4.5" /> {uploadingRx ? "Reading Rx..." : "Upload Rx"}
                <input
                  type="file"
                  accept="image/*,.pdf"
                  disabled={uploadingRx}
                  onChange={handleFileChange}
                  className="hidden"
                />
              </label>
            </div>
          )}
        </div>

        {showManualForm && canVerifyRx && (
          <form
            onSubmit={async (e) => {
              e.preventDefault();
              if (!manualBrand.trim()) return;
              const err = await onCreateManualRx({
                doctor_name: manualDoctor.trim() || "Family Doctor",
                brand_name: manualBrand.trim(),
                strength: manualStrength.trim(),
                course_type: manualCourse,
                schedule_slots: manualCourse === "as_needed_sos" ? ["sos"] : manualSlots,
                timing_instruction: manualTiming,
                duration_days:
                  manualCourse === "fixed_duration" ? parseInt(manualDays, 10) || 5 : null,
                reminder_time:
                  manualCourse === "as_needed_sos" ? undefined : manualReminderTime,
              });
              if (err) {
                setUploadNotice(err);
              } else {
                setManualBrand("");
                setManualStrength("");
                setShowManualForm(false);
                setUploadNotice(
                  "Medicine added below — check the details & reminder time, then tap Verify & Activate Schedule."
                );
              }
            }}
            className="mt-4 space-y-3 rounded-2xl border border-teal-200 bg-teal-50/40 p-4"
          >
            <div className="grid gap-3 sm:grid-cols-3">
              <input
                type="text"
                required
                value={manualBrand}
                onChange={(e) => setManualBrand(e.target.value)}
                placeholder="Medicine (e.g. Dolo 650, Pan-D)"
                className="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm"
              />
              <input
                type="text"
                value={manualStrength}
                onChange={(e) => setManualStrength(e.target.value)}
                placeholder="Strength (e.g. 500 mg)"
                className="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm"
              />
              <input
                type="text"
                value={manualDoctor}
                onChange={(e) => setManualDoctor(e.target.value)}
                placeholder="Doctor Name (optional)"
                className="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm"
              />
            </div>

            {manualCourse !== "as_needed_sos" && (
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="text-xs font-bold text-slate-700">Schedule:</span>
                  {SLOT_OPTIONS.map((slot) => {
                    const active = manualSlots.includes(slot.id);
                    return (
                      <button
                        key={slot.id}
                        type="button"
                        onClick={() => setManualSlots((prev) => toggleSlot(prev, slot.id))}
                        className={`rounded-xl px-3 py-1.5 text-xs font-bold transition ${
                          active
                            ? "bg-teal-700 text-white"
                            : "border border-slate-300 bg-white text-slate-700 hover:bg-slate-100"
                        }`}
                      >
                        {slot.label}
                      </button>
                    );
                  })}
                </div>

                <label className="inline-flex items-center gap-2 text-xs font-bold text-slate-700">
                  <Clock className="h-3.5 w-3.5 text-teal-700" /> Reminder Time:
                  <input
                    type="time"
                    value={manualReminderTime}
                    onChange={(e) => setManualReminderTime(e.target.value)}
                    className="rounded-xl border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-semibold text-slate-900"
                  />
                </label>
              </div>
            )}

            <div className="grid gap-3 sm:grid-cols-3">
              <select
                value={manualTiming}
                onChange={(e) => setManualTiming(e.target.value)}
                className="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm"
              >
                <option value="Before food">Before food (Khali pet)</option>
                <option value="After food">After food (Khane ke baad)</option>
                <option value="At bedtime">At bedtime (Sone se pehle)</option>
              </select>

              <div className="flex gap-2">
                <select
                  value={manualCourse}
                  onChange={(e) =>
                    setManualCourse(
                      e.target.value as "fixed_duration" | "ongoing" | "as_needed_sos"
                    )
                  }
                  className="flex-1 rounded-xl border border-slate-300 bg-white px-2.5 py-2 text-sm"
                >
                  <option value="fixed_duration">Fixed days</option>
                  <option value="ongoing">Ongoing</option>
                  <option value="as_needed_sos">SOS</option>
                </select>
                {manualCourse === "fixed_duration" && (
                  <input
                    type="number"
                    min={1}
                    value={manualDays}
                    onChange={(e) => setManualDays(e.target.value)}
                    className="w-20 rounded-xl border border-slate-300 bg-white px-2.5 py-2 text-sm"
                    title="Days"
                  />
                )}
              </div>

              <button
                type="submit"
                className="rounded-xl bg-teal-700 px-4 py-2 text-sm font-bold text-white hover:bg-teal-800"
              >
                + Add Medicine
              </button>
            </div>
          </form>
        )}

        {canVerifyRx && (
          <p className="mt-4 flex items-center gap-2 rounded-2xl border border-teal-100 bg-teal-50/50 px-3.5 py-2.5 text-xs font-medium text-teal-900">
            <ShieldAlert className="h-4 w-4 shrink-0 text-teal-700" />
            Every uploaded prescription photo or manual entry is automatically checked against your
            allergies and active medicines before activation.
          </p>
        )}

        {uploadNotice && (
          <div className="mt-4 rounded-2xl border border-amber-300 bg-amber-50 p-4 text-sm text-amber-950">
            {uploadNotice}
          </div>
        )}

        {/* Official PMBI Jan Aushadhi Price Finder (2,453 Official Items) */}
        <div className="mt-4 rounded-2xl border border-sky-200/80 bg-sky-50/50 p-3.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1.5 text-xs font-extrabold text-sky-950">
              <Search className="h-3.5 w-3.5 text-sky-700" /> Official Jan Aushadhi MRP Finder
            </span>
            <span className="text-[11px] font-semibold text-sky-800">
              Source: PMBI Government List (2,453 official items • janaushadhi.gov.in)
            </span>
          </div>
          <div className="mt-2 flex gap-2">
            <input
              type="text"
              value={pmbiQuery}
              onChange={(e) => void handlePmbiSearch(e.target.value)}
              placeholder="Search generic or brand (e.g. Paracetamol, Metformin, Azithromycin, Dolo)..."
              className="flex min-h-[38px] flex-1 rounded-xl border border-sky-200 bg-white px-3 text-xs text-slate-900 placeholder:text-slate-400 focus:border-teal-600 focus:outline-none"
            />
            {pmbiQuery && (
              <button
                type="button"
                onClick={() => {
                  setPmbiQuery("");
                  setPmbiResults([]);
                }}
                className="rounded-xl border border-slate-300 bg-white px-2.5 text-xs font-semibold text-slate-600 hover:bg-slate-100"
              >
                Clear
              </button>
            )}
          </div>
          {pmbiBusy && <p className="mt-2 text-xs text-sky-800">Searching official PMBI catalog...</p>}
          {pmbiResults.length > 0 && (
            <div className="mt-2.5 space-y-1.5">
              {pmbiResults.map((item) => (
                <div
                  key={item.code}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-sky-200 bg-white px-3 py-2 text-xs"
                >
                  <div className="min-w-0">
                    <p className="font-bold text-slate-900">
                      #{item.code} • {item.name}
                    </p>
                    <p className="text-[11px] text-slate-500">
                      {item.group} • Pack: {item.unit}
                    </p>
                  </div>
                  <div className="flex items-center gap-2">
                    <span className="rounded-lg bg-emerald-100 px-2.5 py-1 font-extrabold text-emerald-900">
                      {item.mrp > 0 ? `₹${item.mrp.toFixed(2)}` : "Updating"}
                    </span>
                    {canVerifyRx && (
                      <button
                        type="button"
                        onClick={() => {
                          setManualBrand(item.name);
                          setManualStrength(item.unit);
                          setShowManualForm(true);
                        }}
                        className="rounded-lg bg-teal-700 px-2.5 py-1 text-[11px] font-bold text-white hover:bg-teal-800"
                      >
                        + Use
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* AI Handwriting OCR & Fine-Tuning Dataset Bar */}
        {canVerifyRx && (
          <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-slate-200 bg-slate-50/70 px-3.5 py-2.5 text-xs">
            <div className="space-y-0.5">
              <p className="font-bold text-slate-800">
                Handwriting OCR Engine:{" "}
                <span className="text-teal-800">{rxVisionLabel || "Multi-Stage Rx Parser"}</span>
              </p>
              <p className="text-[11px] text-slate-600">
                Verified training pairs: <strong>{ocrStats?.verified_samples ?? 0}</strong> •
                Learned doctor corrections: <strong>{ocrStats?.learned_lexicon_entries ?? 0}</strong>
                {ocrStats?.exact_match_accuracy_pct !== null &&
                  ocrStats?.exact_match_accuracy_pct !== undefined &&
                  ` • Exact match: ${ocrStats.exact_match_accuracy_pct}%`}
              </p>
            </div>
            {careProfileId && actorUserId && (
              <a
                href={`/api/v1/carerx/training-dataset/export?care_profile_id=${encodeURIComponent(careProfileId)}&actor_user_id=${encodeURIComponent(actorUserId)}&include_unverified=true`}
                download="carerakho_rx_ocr_training.jsonl"
                className="inline-flex min-h-[34px] items-center gap-1.5 rounded-xl border border-slate-300 bg-white px-3 text-[11px] font-bold text-slate-800 hover:bg-slate-100"
              >
                Export Training Data (.jsonl)
              </a>
            )}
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
                    <span className="text-xs text-slate-500">
                      • {formatRxSource(rx.extraction_source)}
                    </span>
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

                {canVerifyRx && onDeletePrescription && (
                  <div className="flex items-center gap-1.5">
                    {confirmDeleteRxId === rx.id ? (
                      <>
                        <button
                          type="button"
                          onClick={async () => {
                            const err = await onDeletePrescription(rx.id);
                            setConfirmDeleteRxId(null);
                            if (err) setUploadNotice(err);
                          }}
                          className="inline-flex min-h-[34px] items-center gap-1 rounded-xl bg-rose-600 px-3 text-xs font-bold text-white hover:bg-rose-700"
                        >
                          <Trash2 className="h-3.5 w-3.5" /> Confirm Delete Rx
                        </button>
                        <button
                          type="button"
                          onClick={() => setConfirmDeleteRxId(null)}
                          className="inline-flex min-h-[34px] items-center rounded-xl border border-slate-300 bg-white px-2.5 text-xs font-semibold text-slate-700"
                        >
                          Cancel
                        </button>
                      </>
                    ) : (
                      <button
                        type="button"
                        onClick={() => setConfirmDeleteRxId(rx.id)}
                        className="inline-flex min-h-[34px] items-center gap-1 rounded-xl border border-rose-200 bg-rose-50 px-3 text-xs font-bold text-rose-800 hover:bg-rose-100"
                      >
                        <Trash2 className="h-3.5 w-3.5" /> Delete Rx
                      </button>
                    )}
                  </div>
                )}
              </div>

              {/* Pre-verification Safety Warnings */}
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
                      <p className="mt-1 text-xs opacity-75">{finding.source_citation}</p>
                    </div>
                  ))}
                </div>
              )}

              {/* Medicine Rows */}
              <div className="mt-4 space-y-3">
                {rx.regimens.map((reg) => {
                  const edit = getEditState(reg);
                  const isUncertain = reg.confidence_status === "uncertain";
                  const isEditingThis = editingRegId === reg.id;

                  return (
                    <div
                      key={reg.id}
                      className={`rounded-2xl border p-4 ${
                        isPending && isUncertain
                          ? "border-amber-300 bg-amber-50/50"
                          : "border-slate-200 bg-slate-50/50"
                      }`}
                    >
                      {!isEditingThis ? (
                        <>
                          <div className="flex flex-wrap items-start justify-between gap-2">
                            <div>
                              <h3 className="text-lg font-bold text-slate-900">
                                {reg.brand_name}{" "}
                                {reg.strength && (
                                  <span className="text-sm font-semibold text-teal-800">
                                    {reg.strength}{" "}
                                  </span>
                                )}
                                <span className="text-sm font-normal text-slate-600">
                                  ({reg.salts.join(" + ")})
                                </span>
                              </h3>
                              <p className="text-sm text-slate-700">
                                {language === "en" ? reg.purpose_en : reg.purpose_hi}
                              </p>
                              <div className="mt-1.5 flex flex-wrap items-center gap-2 text-xs text-slate-600">
                                <span>
                                  <strong>
                                    {reg.course_type === "as_needed_sos"
                                      ? "As Needed (SOS)"
                                      : `${reg.course_type.replace("_", " ")} • ${reg.schedule_slots.join(", ")}`}
                                  </strong>{" "}
                                  • {reg.timing_instruction}
                                  {reg.duration_days ? ` • ${reg.duration_days} days` : ""}
                                  {reg.calculated_total_units
                                    ? ` • ${reg.calculated_total_units} units`
                                    : ""}
                                </span>
                                {reg.course_type !== "as_needed_sos" && reg.reminder_time && (
                                  <span className="inline-flex items-center gap-1 rounded-lg bg-teal-100 px-2 py-0.5 font-bold text-teal-900">
                                    <Clock className="h-3 w-3" /> Reminder:{" "}
                                    {formatTime24To12(reg.reminder_time)}
                                  </span>
                                )}
                              </div>
                              {reg.jan_aushadhi_note && (
                                <p className="mt-1 text-xs font-medium text-teal-800">
                                  💡 {reg.jan_aushadhi_note}
                                </p>
                              )}
                            </div>

                            {canVerifyRx && (
                              <div className="flex flex-wrap items-center gap-1.5">
                                {isPending && isUncertain && (
                                  <span className="inline-flex items-center gap-1 rounded-full bg-amber-200 px-3 py-1 text-xs font-bold text-amber-950">
                                    <AlertTriangle className="h-3.5 w-3.5" /> Review:{" "}
                                    {reg.uncertain_fields.join(", ")}
                                  </span>
                                )}
                                {onUpdateRegimen && (
                                  <button
                                    type="button"
                                    onClick={() => startEditingRegimen(reg)}
                                    className="inline-flex min-h-[34px] items-center gap-1 rounded-xl border border-slate-300 bg-white px-2.5 text-xs font-bold text-slate-800 hover:bg-slate-100"
                                  >
                                    <Pencil className="h-3.5 w-3.5" /> Edit
                                  </button>
                                )}
                                {onDeleteRegimen &&
                                  (confirmDeleteRegId === reg.id ? (
                                    <>
                                      <button
                                        type="button"
                                        onClick={async () => {
                                          const err = await onDeleteRegimen(reg.id);
                                          setConfirmDeleteRegId(null);
                                          if (err) setUploadNotice(err);
                                        }}
                                        className="inline-flex min-h-[34px] items-center gap-1 rounded-xl bg-rose-600 px-2.5 text-xs font-bold text-white hover:bg-rose-700"
                                      >
                                        <Trash2 className="h-3.5 w-3.5" /> Remove
                                      </button>
                                      <button
                                        type="button"
                                        onClick={() => setConfirmDeleteRegId(null)}
                                        className="inline-flex min-h-[34px] items-center rounded-xl border border-slate-300 bg-white px-2 text-xs font-semibold text-slate-700"
                                      >
                                        Cancel
                                      </button>
                                    </>
                                  ) : (
                                    <button
                                      type="button"
                                      onClick={() => setConfirmDeleteRegId(reg.id)}
                                      className="inline-flex min-h-[34px] items-center gap-1 rounded-xl border border-rose-200 bg-rose-50 px-2.5 text-xs font-bold text-rose-800 hover:bg-rose-100"
                                    >
                                      <Trash2 className="h-3.5 w-3.5" /> Delete
                                    </button>
                                  ))}
                              </div>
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
                                Confirmed accurate
                              </label>
                            </div>
                          )}
                        </>
                      ) : (
                        /* Inline Medicine Edit Form (works for pending & active medicines!) */
                        <form
                          onSubmit={async (e) => {
                            e.preventDefault();
                            if (!onUpdateRegimen || !editBrand.trim()) return;
                            setSavingEdit(true);
                            setEditError(null);
                            try {
                              const err = await onUpdateRegimen(reg.id, {
                                brand_name: editBrand.trim(),
                                strength: editStrength.trim(),
                                course_type: editCourse,
                                schedule_slots:
                                  editCourse === "as_needed_sos" ? ["sos"] : editSlots,
                                timing_instruction: editTiming,
                                duration_days:
                                  editCourse === "fixed_duration"
                                    ? parseInt(editDays, 10) || 5
                                    : null,
                                reminder_time:
                                  editCourse === "as_needed_sos" ? "" : editReminderTime,
                              });
                              if (err) {
                                setEditError(err);
                              } else {
                                setEditingRegId(null);
                              }
                            } finally {
                              setSavingEdit(false);
                            }
                          }}
                          className="space-y-3"
                        >
                          <div className="flex items-center justify-between">
                            <span className="text-xs font-extrabold uppercase tracking-wider text-teal-800">
                              Edit Medicine &amp; Reminder
                            </span>
                            <button
                              type="button"
                              onClick={() => setEditingRegId(null)}
                              className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-xs font-semibold text-slate-600 hover:bg-slate-200"
                            >
                              <X className="h-3.5 w-3.5" /> Close
                            </button>
                          </div>

                          <div className="grid gap-2.5 sm:grid-cols-2">
                            <input
                              type="text"
                              required
                              value={editBrand}
                              onChange={(e) => setEditBrand(e.target.value)}
                              placeholder="Medicine name"
                              className="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm"
                            />
                            <input
                              type="text"
                              value={editStrength}
                              onChange={(e) => setEditStrength(e.target.value)}
                              placeholder="Strength (e.g. 500 mg)"
                              className="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm"
                            />
                          </div>

                          {editCourse !== "as_needed_sos" && (
                            <div className="flex flex-wrap items-center justify-between gap-2.5">
                              <div className="flex flex-wrap gap-1.5">
                                {SLOT_OPTIONS.map((slot) => {
                                  const active = editSlots.includes(slot.id);
                                  return (
                                    <button
                                      key={slot.id}
                                      type="button"
                                      onClick={() =>
                                        setEditSlots((prev) => toggleSlot(prev, slot.id))
                                      }
                                      className={`rounded-xl px-2.5 py-1 text-xs font-bold transition ${
                                        active
                                          ? "bg-teal-700 text-white"
                                          : "border border-slate-300 bg-white text-slate-700 hover:bg-slate-100"
                                      }`}
                                    >
                                      {slot.label}
                                    </button>
                                  );
                                })}
                              </div>
                              <label className="inline-flex items-center gap-1.5 text-xs font-bold text-slate-700">
                                <Clock className="h-3.5 w-3.5 text-teal-700" /> Reminder:
                                <input
                                  type="time"
                                  value={editReminderTime}
                                  onChange={(e) => setEditReminderTime(e.target.value)}
                                  className="rounded-xl border border-slate-300 bg-white px-2.5 py-1 text-xs font-semibold text-slate-900"
                                />
                              </label>
                            </div>
                          )}

                          <div className="grid gap-2.5 sm:grid-cols-3">
                            <select
                              value={editTiming}
                              onChange={(e) => setEditTiming(e.target.value)}
                              className="rounded-xl border border-slate-300 bg-white px-2.5 py-2 text-xs"
                            >
                              <option value="Before food">Before food (Khali pet)</option>
                              <option value="After food">After food (Khane ke baad)</option>
                              <option value="At bedtime">At bedtime (Sone se pehle)</option>
                            </select>

                            <div className="flex gap-2">
                              <select
                                value={editCourse}
                                onChange={(e) =>
                                  setEditCourse(
                                    e.target.value as "fixed_duration" | "ongoing" | "as_needed_sos"
                                  )
                                }
                                className="flex-1 rounded-xl border border-slate-300 bg-white px-2 py-2 text-xs"
                              >
                                <option value="fixed_duration">Fixed days</option>
                                <option value="ongoing">Ongoing</option>
                                <option value="as_needed_sos">SOS</option>
                              </select>
                              {editCourse === "fixed_duration" && (
                                <input
                                  type="number"
                                  min={1}
                                  value={editDays}
                                  onChange={(e) => setEditDays(e.target.value)}
                                  className="w-16 rounded-xl border border-slate-300 bg-white px-2 py-2 text-xs"
                                />
                              )}
                            </div>

                            <button
                              type="submit"
                              disabled={savingEdit}
                              className="inline-flex min-h-[38px] items-center justify-center gap-1 rounded-xl bg-teal-700 px-3 text-xs font-bold text-white hover:bg-teal-800 disabled:opacity-50"
                            >
                              <Check className="h-3.5 w-3.5" />{" "}
                              {savingEdit ? "Saving..." : "Save Changes"}
                            </button>
                          </div>

                          {editError && (
                            <p className="text-xs font-semibold text-rose-700">{editError}</p>
                          )}
                        </form>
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
                          reminder_time: reg.reminder_time,
                          include: edit.include,
                          confirmed_accurate: edit.confirmed_accurate,
                        };
                      });
                      const res = await onVerifyPrescription(rx, payload);
                      if (res.ok) {
                        setUploadNotice(null);
                      }
                      setVerifyFeedback((prev) => ({
                        ...prev,
                        [rx.id]: res.ok
                          ? "Verified and activated cleanly!"
                          : res.error || "Verification blocked.",
                      }));
                    }}
                    className="min-h-[48px] rounded-2xl bg-teal-700 px-6 font-bold text-white hover:bg-teal-800"
                  >
                    ✓ Verify &amp; Activate Schedule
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

        {prescriptions.length === 0 && (
          <div className="rounded-3xl border border-dashed border-slate-300 bg-white p-8 text-center text-sm text-slate-500">
            No prescriptions or medicines added yet. Use &ldquo;Add Medicine Manually&rdquo; or
            &ldquo;Upload Rx&rdquo; above to get started.
          </div>
        )}
      </div>
    </div>
  );
}
