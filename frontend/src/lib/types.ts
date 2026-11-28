export type AppLanguage = "hinglish" | "hi" | "en";

export interface SystemStatus {
  app: string;
  environment: string;
  ai: {
    mode: string;
    groq_stt_enabled: boolean;
    gemini_vision_enabled: boolean;
    ollama_enabled: boolean;
    stt_label: string;
    rx_vision_label: string;
    channels?: {
      telegram_live: boolean;
      telegram_bot_username?: string;
      whatsapp_live: boolean;
      voice_call_live: boolean;
      email_live?: boolean;
      email_provider?: string;
      mcp_enabled: boolean;
    };
  };
}

export interface ChannelEventItem {
  id: string;
  channel: string;
  direction: string;
  message_type: string;
  sender_handle: string;
  inbound_text: string;
  intent: string;
  response_text: string;
  escalation_level: number;
  status: string;
  created_at: string;
}

export interface ChannelLinkItem {
  id: string;
  channel: "telegram" | "whatsapp" | string;
  sender_handle: string;
  external_username?: string | null;
  display_label: string;
  care_profile_id: string;
  care_profile_name: string;
  created_at: string;
}

export interface FamilyUser {
  id: string;
  slug: string;
  display_name: string;
  preferred_language: string;
}

export interface CaregiverGrant {
  membership_id: string;
  caregiver_name: string;
  relationship_label: string;
  status: "active" | "revoked";
  can_view_adherence: boolean;
  can_receive_alerts: boolean;
  can_verify_rx: boolean;
  can_view_documents: boolean;
}

export interface SafetyAlertItem {
  id: string;
  alert_type: string;
  severity: "info" | "warning" | "urgent";
  title: string;
  message_en: string;
  message_hi: string;
  source_citation: string;
  created_at: string;
}

export interface FamilyMemberCard {
  care_profile_id: string;
  slug: string;
  display_name: string;
  age: number;
  relationship_label: string;
  is_owner: boolean;
  consent_active: boolean;
  conditions: string[];
  allergies: string[];
  emergency_contact: string;
  pending_rx_count: number;
  dose_summary: {
    total: number;
    confirmed: number;
    missed: number;
    unconfirmed: number;
  } | null;
  alerts: SafetyAlertItem[];
  permissions: {
    can_view_adherence: boolean;
    can_receive_alerts: boolean;
    can_verify_rx: boolean;
    can_view_documents: boolean;
  };
  caregiver_grants: CaregiverGrant[];
}

export interface FamilyOverviewResponse {
  users: FamilyUser[];
  active_actor: FamilyUser | null;
  members: FamilyMemberCard[];
}

export interface DoseEventItem {
  id: string;
  regimen_id: string;
  brand_name: string;
  salts: string[];
  strength: string;
  purpose_en: string;
  purpose_hi: string;
  timing_instruction: string;
  slot_label: string;
  scheduled_time_label: string;
  status:
    | "scheduled"
    | "confirmed_intake"
    | "reported_missed"
    | "unconfirmed_intake"
    | "skipped_sos";
  confirmation_source: string;
}

export interface TodayCareResponse {
  care_profile: {
    id: string;
    display_name: string;
    age: number;
    emergency_contact: string;
    conditions: string[];
  };
  doses: DoseEventItem[];
  active_regimens: Array<{
    id: string;
    brand_name: string;
    salts: string[];
    strength: string;
    purpose_en: string;
    purpose_hi: string;
    course_type: string;
    schedule_slots: string[];
    timing_instruction: string;
    remaining_units: number | null;
    jan_aushadhi_note: string;
  }>;
  alerts: SafetyAlertItem[];
}

export interface PrescriptionRegimen {
  id: string;
  brand_name: string;
  salts: string[];
  strength: string;
  purpose_en: string;
  purpose_hi: string;
  course_type: "fixed_duration" | "ongoing" | "as_needed_sos";
  schedule_slots: string[];
  timing_instruction: string;
  duration_days: number | null;
  reminder_time?: string;
  calculated_total_units: number | null;
  confidence_status: "high" | "uncertain";
  uncertain_fields: string[];
  jan_aushadhi_note: string;
  is_active: boolean;
}

export interface PrescriptionItem {
  id: string;
  reference_code: string;
  doctor_name: string;
  clinic_name: string;
  clinic_phone: string;
  prescribed_date: string;
  verification_status: "pending_verification" | "verified" | "rejected";
  extraction_source: string;
  notes: string;
  document_accessible: boolean;
  safety_preview: Array<{
    alert_type: string;
    severity: string;
    title: string;
    message_en: string;
    message_hi: string;
    source_citation: string;
  }>;
  regimens: PrescriptionRegimen[];
}

export interface VoiceTurnResponse {
  transcript: string;
  stt_provider: string;
  nlu_provider?: string;
  intent: string;
  needs_confirmation: boolean;
  is_urgent: boolean;
  reply_en: string;
  reply_hi: string;
  notice?: string | null;
  candidate_doses: Array<{
    id: string;
    brand_name: string;
    slot_label: string;
    status: string;
  }>;
  urgent_guidance?: {
    id: string;
    title: string;
    message_en: string;
    message_hi: string;
    emergency_contact: string;
  } | null;
}

export interface TimelineResponse {
  care_profile_id: string;
  events: Array<{
    id: string;
    category: string;
    title: string;
    summary: string;
    provenance: string;
    timestamp: string;
  }>;
  recent_audit_logs: Array<{
    id: string;
    action: string;
    resource_type: string;
    created_at: string;
  }>;
}

export interface OcrTrainingStats {
  total_samples: number;
  verified_samples: number;
  exact_match_accuracy_pct: number | null;
  learned_lexicon_entries: number;
  active_vision_models: string[];
  export_format: string;
  training_export_ready: boolean;
}

export interface FamilyMomentReaction {
  id: string;
  author_user_id: string;
  author_name: string;
  message: string;
  created_at: string;
}

export interface FamilyMomentItem {
  id: string;
  care_profile_id: string;
  author_user_id: string;
  author_name: string;
  prompt_text: string;
  mood: "happy" | "grateful" | "missing_family" | "calm" | string;
  story_text: string;
  song_or_memory_title: string;
  media_kind: "none" | "audio" | "video" | string;
  media_filename: string;
  has_media: boolean;
  reunion_schedule: string;
  reactions: FamilyMomentReaction[];
  created_at: string;
}

export interface FamilyMomentsResponse {
  care_profile_id: string;
  prompts: string[];
  reunion_schedule: string;
  moments: FamilyMomentItem[];
}

export interface DailyConnectBundle {
  date: string;
  tidbit: {
    topic: string;
    title_hi: string;
    title_en: string;
    summary_hi: string;
    summary_en: string;
  };
  joke: {
    joke_hi: string;
    joke_en: string;
  };
  puzzles: Array<{
    id: string;
    question_hi: string;
    question_en: string;
    options: string[];
    correct_index: number;
  }>;
  leaderboard: Array<{
    user_id: string;
    name: string;
    points: number;
    answered_today: string[];
  }>;
  reactions: Array<{
    id: string;
    author_name: string;
    target: string;
    note: string;
    created_at: string;
  }>;
  saved_caretakers: Array<{
    name: string;
    relationship: string;
    phone_number: string;
    telegram_username: string;
    email: string;
  }>;
}
