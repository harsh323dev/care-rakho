/**
 * CareRakho — Flagsmith Frontend Feature Flag Hook
 *
 * Fetches feature flag states from the CareRakho backend /api/v1/flags endpoint.
 * Uses an anonymous, session-scoped identifier (never any patient PII).
 *
 * Usage:
 *   const { flags, variant, loading } = useFlagsmith(sessionId);
 *   if (flags.daily_connect_panel_enabled?.enabled) { ... }
 *   if (variant === 'treatment') { // show voice-first onboarding }
 *
 * Safe defaults (all non-critical features ON, A/B in 'control') are used
 * when the network is unavailable or the backend has no Flagsmith key set.
 */

"use client";

import { useCallback, useEffect, useRef, useState } from "react";

export type FlagState = {
  enabled: boolean;
  value: string | boolean | null;
};

export type AllFlags = {
  daily_connect_panel_enabled?: FlagState;
  voice_first_onboarding?: FlagState;
  telegram_bot_banner_enabled?: FlagState;
  family_reunion_nudge_enabled?: FlagState;
  caretaker_invite_multichannel?: FlagState;
};

// Safe defaults — identical to backend _SAFE_DEFAULTS
const SAFE_DEFAULTS: AllFlags = {
  daily_connect_panel_enabled: { enabled: true, value: true },
  voice_first_onboarding: { enabled: false, value: "control" },
  telegram_bot_banner_enabled: { enabled: true, value: true },
  family_reunion_nudge_enabled: { enabled: true, value: true },
  caretaker_invite_multichannel: { enabled: true, value: true },
};

type FlagsmithState = {
  flags: AllFlags;
  /** Shorthand: the current A/B variant for voice_first_onboarding */
  variant: "control" | "treatment";
  loading: boolean;
  sdkAvailable: boolean;
};

/**
 * Returns a stable anonymous session ID for this browser tab.
 * Uses sessionStorage so the same user gets the same variant during a session.
 * No PII is ever stored.
 */
function getAnonymousSessionId(): string {
  if (typeof window === "undefined") return "ssr-fallback";
  const KEY = "cr_anon_session_id";
  let id = sessionStorage.getItem(KEY);
  if (!id) {
    id = crypto.randomUUID();
    sessionStorage.setItem(KEY, id);
  }
  return id;
}

export function useFlagsmith(sessionId?: string): FlagsmithState {
  const [state, setState] = useState<FlagsmithState>({
    flags: SAFE_DEFAULTS,
    variant: "control",
    loading: true,
    sdkAvailable: false,
  });

  const resolvedId = sessionId ?? getAnonymousSessionId();
  const fetchedRef = useRef(false);

  const fetchFlags = useCallback(async () => {
    if (fetchedRef.current) return;
    fetchedRef.current = true;

    try {
      const res = await fetch(
        `/api/v1/flags?session_id=${encodeURIComponent(resolvedId)}`
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      const flags: AllFlags = data.flags ?? {};
      const variantValue = flags.voice_first_onboarding?.value;
      const variant: "control" | "treatment" =
        variantValue === "treatment" ? "treatment" : "control";
      setState({
        flags,
        variant,
        loading: false,
        sdkAvailable: Boolean(data.sdk?.sdk_available),
      });
    } catch {
      // Network error or backend unavailable — use safe defaults silently
      setState({
        flags: SAFE_DEFAULTS,
        variant: "control",
        loading: false,
        sdkAvailable: false,
      });
    }
  }, [resolvedId]);

  useEffect(() => {
    fetchFlags();
  }, [fetchFlags]);

  return state;
}

/**
 * Record that this session was shown an experiment variant.
 * Call once per session when the onboarding UI first renders.
 */
export async function trackExposure(
  sessionId: string,
  variant: "control" | "treatment"
): Promise<void> {
  try {
    await fetch("/api/v1/flags/experiment/exposure", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        flag_name: "voice_first_onboarding",
        variant,
        session_id: sessionId,
      }),
    });
  } catch {
    // Non-critical — silently swallow network errors
  }
}

/**
 * Record that this session completed the onboarding conversion event.
 * Call once when the user successfully creates their first care profile.
 */
export async function trackConversion(sessionId: string): Promise<void> {
  try {
    await fetch("/api/v1/flags/experiment/conversion", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        flag_name: "voice_first_onboarding",
        metric: "onboarding_completed",
        session_id: sessionId,
      }),
    });
  } catch {
    // Non-critical — silently swallow network errors
  }
}
