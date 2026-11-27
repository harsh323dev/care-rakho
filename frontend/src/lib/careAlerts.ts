import type { AppLanguage } from "@/lib/types";

/**
 * Speak a bilingual health reminder or reply out loud via Web Speech API.
 */
export function speakCareMessage(text: string, language: AppLanguage): void {
  if (typeof window === "undefined" || !("speechSynthesis" in window) || !text.trim()) {
    return;
  }
  const synth = window.speechSynthesis;
  synth.cancel();
  if (synth.paused) {
    synth.resume();
  }
  const targetLang = language === "en" ? "en-IN" : "hi-IN";
  const utter = new SpeechSynthesisUtterance(text);
  utter.lang = targetLang;
  utter.rate = 0.98;

  const voices = synth.getVoices();
  const matchedVoice =
    voices.find((v) => v.lang.toLowerCase() === targetLang.toLowerCase()) ||
    voices.find((v) => v.lang.toLowerCase().startsWith(language === "en" ? "en" : "hi"));
  if (matchedVoice) {
    utter.voice = matchedVoice;
  }

  window.setTimeout(() => {
    try {
      synth.speak(utter);
    } catch {
      // Ignore blocked TTS autoplay in restricted contexts
    }
  }, 25);
}

export function stopCareSpeech(): void {
  if (typeof window !== "undefined" && "speechSynthesis" in window) {
    window.speechSynthesis.cancel();
  }
}

/**
 * Play a gentle, zero-dependency phone ringtone using Web Audio API.
 * Returns a stop() function to silence it immediately on answer/dismiss.
 */
export function startCareRingtone(): () => void {
  if (typeof window === "undefined") return () => {};
  const AudioCtx =
    window.AudioContext ||
    (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
  if (!AudioCtx) return () => {};

  let stopped = false;
  let intervalId: number | null = null;
  let ctx: AudioContext | null = null;

  const playChime = () => {
    if (stopped) return;
    try {
      if (!ctx) ctx = new AudioCtx();
      if (ctx.state === "suspended") {
        void ctx.resume();
      }
      const now = ctx.currentTime;
      const notes = [523.25, 659.25]; // Soft C5 -> E5 chime
      notes.forEach((freq, idx) => {
        if (!ctx) return;
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = "sine";
        osc.frequency.setValueAtTime(freq, now + idx * 0.16);
        gain.gain.setValueAtTime(0.0001, now + idx * 0.16);
        gain.gain.exponentialRampToValueAtTime(0.12, now + idx * 0.16 + 0.03);
        gain.gain.exponentialRampToValueAtTime(0.0001, now + idx * 0.16 + 0.35);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(now + idx * 0.16);
        osc.stop(now + idx * 0.16 + 0.38);
      });
    } catch {
      // Ignore Web Audio blocks when triggered without user gesture
    }
  };

  playChime();
  intervalId = window.setInterval(playChime, 1800);

  return () => {
    stopped = true;
    if (intervalId !== null) {
      window.clearInterval(intervalId);
    }
    if (ctx && ctx.state !== "closed") {
      void ctx.close().catch(() => {});
    }
  };
}

/**
 * Show a browser notification when permission is granted.
 */
export function showCareNotification(title: string, body: string): boolean {
  if (typeof window === "undefined" || !("Notification" in window)) return false;
  if (Notification.permission !== "granted") return false;
  try {
    new Notification(title, {
      body,
      icon: "/icon-192.png",
      badge: "/icon-192.png",
      tag: "carerakho-dose-reminder",
    });
    return true;
  } catch {
    return false;
  }
}

/**
 * Share CareRakho natively on mobile or copy a ready-to-send invite link on desktop.
 */
export async function shareCareRakhoInvite(
  botUsername?: string
): Promise<"shared" | "copied" | "failed"> {
  if (typeof window === "undefined") return "failed";
  const appUrl = window.location.origin;
  const tgPart = botUsername ? ` Telegram Bot: https://t.me/${botUsername}` : "";
  const shareText = `Have you checked out CareRakho? Speak in Hindi, Hinglish, or English to check medicines, snap prescriptions for automatic allergy/salt safety alerts, and set free Telegram + spoken reminder calls for parents.${tgPart}`;

  if (typeof navigator !== "undefined" && typeof navigator.share === "function") {
    try {
      await navigator.share({
        title: "CareRakho — Family Medicine & Voice Companion",
        text: shareText,
        url: appUrl,
      });
      return "shared";
    } catch {
      // User dismissed native share or browser rejected; fall back to clipboard
    }
  }

  try {
    await navigator.clipboard.writeText(`${shareText} ${appUrl}`);
    return "copied";
  } catch {
    return "failed";
  }
}
