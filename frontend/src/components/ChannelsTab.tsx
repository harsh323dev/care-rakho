"use client";

import { useEffect, useRef, useState } from "react";
import {
  Bot,
  Check,
  CheckCheck,
  Copy,
  ExternalLink,
  FileUp,
  Link2,
  Mic,
  PhoneCall,
  PhoneForwarded,
  PhoneIncoming,
  PhoneOff,
  RefreshCw,
  Send,
  ShieldAlert,
  Sparkles,
  Unlink,
  Wifi,
} from "lucide-react";
import type {
  AppLanguage,
  ChannelEventItem,
  ChannelLinkItem,
  SystemStatus,
} from "@/lib/types";

interface ChannelsTabProps {
  language: AppLanguage;
  patientName: string;
  selectedProfileId: string;
  channelEvents: ChannelEventItem[];
  channelLinks: ChannelLinkItem[];
  systemStatus: SystemStatus | null;
  onSimulateMessage: (payload: {
    channel: "whatsapp" | "telegram";
    message_type: "text" | "voice_note" | "rx_photo";
    text?: string;
    file?: File;
  }) => Promise<{ reply_hi?: string; reply_en?: string; error?: string; generated_pin?: string }>;
  onDispatchReminder: (payload: {
    channel: "whatsapp" | "telegram";
    simulate_unanswered: boolean;
  }) => Promise<{ status?: string; reminder_text?: string; call_script?: string; error?: string }>;
  onGenerateLinkCode?: (
    careProfileId: string
  ) => Promise<{ link_code?: string; command?: string; deep_link?: string | null; error?: string }>;
  onUnlinkChannel?: (linkId: string) => Promise<void>;
  onRefresh?: () => Promise<void>;
  onOpenAuthModal?: () => void;
}

interface SimulatedChatMessage {
  id: string;
  sender: "user" | "bot";
  text: string;
  time: string;
  type: "text" | "voice_note" | "rx_photo" | "pin";
  pinCode?: string;
}

export function ChannelsTab({
  language,
  patientName,
  selectedProfileId,
  channelEvents,
  channelLinks,
  systemStatus,
  onSimulateMessage,
  onDispatchReminder,
  onGenerateLinkCode,
  onUnlinkChannel,
  onRefresh,
  onOpenAuthModal,
}: ChannelsTabProps) {
  const [channel, setChannel] = useState<"whatsapp" | "telegram">("telegram");
  const [messageText, setMessageText] = useState("");
  const [busy, setBusy] = useState(false);
  const [linkCommand, setLinkCommand] = useState<string | null>(null);
  const [linkDeepLink, setLinkDeepLink] = useState<string | null>(null);
  const [linkCopied, setLinkCopied] = useState(false);
  const [linkError, setLinkError] = useState<string | null>(null);

  // In-phone simulated chat messages
  const [chatMessages, setChatMessages] = useState<SimulatedChatMessage[]>([
    {
      id: "welcome-1",
      sender: "bot",
      text:
        "Namaste! 🙏 CareRakho Health Bot par aapka swagat hai. Yahan aap bina kisi app ke apni dawai ki photo bhej sakte hain ya bol kar puch sakte hain: 'Aaj kaunsi dawai leni hai?'.",
      time: "9:41 AM",
      type: "text",
    },
  ]);

  // Phone Call simulation overlay
  const [incomingCall, setIncomingCall] = useState<{
    active: boolean;
    callerName: string;
    script: string;
    answered: boolean;
    callSeconds: number;
  }>({
    active: false,
    callerName: "CareRakho Urgent Health Call",
    script: "",
    answered: false,
    callSeconds: 0,
  });

  const chatScrollRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (chatScrollRef.current) {
      chatScrollRef.current.scrollTop = chatScrollRef.current.scrollHeight;
    }
  }, [chatMessages]);

  useEffect(() => {
    let interval: NodeJS.Timeout | null = null;
    if (incomingCall.active && incomingCall.answered) {
      interval = setInterval(() => {
        setIncomingCall((prev) => ({ ...prev, callSeconds: prev.callSeconds + 1 }));
      }, 1000);
    }
    return () => {
      if (interval) clearInterval(interval);
    };
  }, [incomingCall.active, incomingCall.answered]);

  function speakAloud(text: string) {
    if (typeof window === "undefined" || !("speechSynthesis" in window)) return;
    window.speechSynthesis.cancel();
    const utter = new SpeechSynthesisUtterance(text);
    utter.lang = language === "en" ? "en-IN" : "hi-IN";
    utter.rate = 0.95;
    window.speechSynthesis.speak(utter);
  }

  async function handleSendText(textToSend: string, asVoice = false) {
    const clean = textToSend.trim();
    if (!clean || busy) return;
    setBusy(true);

    const nowStr = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    const userMsg: SimulatedChatMessage = {
      id: `user-${Date.now()}`,
      sender: "user",
      text: clean,
      time: nowStr,
      type: asVoice ? "voice_note" : "text",
    };
    setChatMessages((prev) => [...prev, userMsg]);
    setMessageText("");

    try {
      const res = await onSimulateMessage({
        channel,
        message_type: asVoice ? "voice_note" : "text",
        text: clean,
      });

      const replyBody =
        res.error ||
        (language === "en"
          ? res.reply_en || res.reply_hi || "Delivered."
          : res.reply_hi || res.reply_en || "Delivered.");

      const botMsg: SimulatedChatMessage = {
        id: `bot-${Date.now()}`,
        sender: "bot",
        text: replyBody,
        time: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
        type: res.generated_pin ? "pin" : asVoice ? "voice_note" : "text",
        pinCode: res.generated_pin,
      };
      setChatMessages((prev) => [...prev, botMsg]);

      // If user texted or simulated voice, speak the reply out loud for realistic demo!
      speakAloud(replyBody);
    } finally {
      setBusy(false);
    }
  }

  async function handleRxUpload(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file || busy) return;
    setBusy(true);
    const nowStr = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    setChatMessages((prev) => [
      ...prev,
      {
        id: `user-rx-${Date.now()}`,
        sender: "user",
        text: `[Prescription Photo: ${file.name}]`,
        time: nowStr,
        type: "rx_photo",
      },
    ]);

    try {
      const res = await onSimulateMessage({
        channel,
        message_type: "rx_photo",
        file,
      });
      const reply =
        res.error || (language === "en" ? res.reply_en || "" : res.reply_hi || "");
      setChatMessages((prev) => [
        ...prev,
        {
          id: `bot-rx-${Date.now()}`,
          sender: "bot",
          text: reply,
          time: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
          type: "text",
        },
      ]);
      speakAloud(reply);
    } finally {
      setBusy(false);
      e.target.value = "";
    }
  }

  async function triggerReminderOrEscalate(escalateNow: boolean) {
    setBusy(true);
    try {
      const res = await onDispatchReminder({ channel, simulate_unanswered: escalateNow });
      if (res.error) {
        setChatMessages((prev) => [
          ...prev,
          {
            id: `sys-${Date.now()}`,
            sender: "bot",
            text: `Alert: ${res.error}`,
            time: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
            type: "text",
          },
        ]);
      } else if (res.call_script) {
        // Trigger realistic Phone Call Screen simulation!
        setIncomingCall({
          active: true,
          callerName: "CareRakho Health Caller (+91 8000-CAREC)",
          script: res.call_script,
          answered: false,
          callSeconds: 0,
        });
        speakAloud(res.call_script);
      } else if (res.reminder_text) {
        setChatMessages((prev) => [
          ...prev,
          {
            id: `bot-rem-${Date.now()}`,
            sender: "bot",
            text: `⏰ Reminder: ${res.reminder_text}`,
            time: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
            type: "text",
          },
        ]);
        speakAloud(res.reminder_text);
      }
    } finally {
      setBusy(false);
    }
  }

  function answerCall() {
    setIncomingCall((prev) => ({ ...prev, answered: true }));
    speakAloud(incomingCall.script);
  }

  function endCall() {
    if (typeof window !== "undefined" && "speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
    setIncomingCall({
      active: false,
      callerName: "",
      script: "",
      answered: false,
      callSeconds: 0,
    });
  }

  const channelsMeta = systemStatus?.ai.channels;

  return (
    <div className="space-y-6">
      {/* Overview & Live Mode Banner */}
      <section className="rounded-3xl border border-teal-200/80 bg-gradient-to-r from-teal-500/10 via-emerald-500/5 to-teal-500/10 p-5 shadow-sm sm:p-6">
        <div className="flex flex-col space-y-1">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-3">
              <div className="flex h-11 w-11 items-center justify-center rounded-2xl bg-teal-700 text-white shadow-md shadow-teal-700/20">
                <Bot className="h-6 w-6" />
              </div>
              <div>
                <h2 className="text-xl font-extrabold tracking-tight text-slate-900">
                  Omnichannel WhatsApp, Telegram & Auto-Call Hub
                </h2>
                <p className="text-xs text-slate-600">
                  Zero learning curve for elders. Everything runs directly from chat apps without downloading anything.
                </p>
              </div>
            </div>

            <div className="flex flex-wrap gap-1.5">
              <span
                className={`inline-flex items-center gap-1 rounded-full px-3 py-1 text-xs font-bold ${
                  channelsMeta?.whatsapp_live
                    ? "bg-emerald-100 text-emerald-800"
                    : "bg-slate-100 text-slate-700"
                }`}
              >
                WhatsApp: {channelsMeta?.whatsapp_live ? "Live Cloud API" : "Sim + Webhook Ready"}
              </span>
              <span
                className={`inline-flex items-center gap-1 rounded-full px-3 py-1 text-xs font-bold ${
                  channelsMeta?.telegram_live
                    ? "bg-emerald-100 text-emerald-800"
                    : "bg-slate-100 text-slate-700"
                }`}
              >
                Telegram: {channelsMeta?.telegram_live ? "Live Bot API" : "Sim + Webhook Ready"}
              </span>
              <span className="inline-flex items-center gap-1 rounded-full bg-teal-100 px-3 py-1 text-xs font-bold text-teal-900">
                Auto-Call: Active
              </span>
            </div>
          </div>
        </div>
      </section>

      {/* Main Grid: Interactive Smartphone Mockup + Escalation Controls */}
      <div className="grid gap-6 lg:grid-cols-12">
        {/* Left Column: Realistic Interactive Smartphone Mockup (7 cols) */}
        <div className="lg:col-span-7">
          <div className="mx-auto max-w-md rounded-[38px] border-8 border-slate-900 bg-slate-900 p-2 shadow-2xl">
            {/* Phone Screen Frame */}
            <div
              className={`relative flex min-h-[560px] flex-col overflow-hidden rounded-[28px] ${
                channel === "whatsapp" ? "wa-wallpaper" : "tg-wallpaper text-white"
              }`}
            >
              {/* Phone Status Bar */}
              <div
                className={`flex items-center justify-between px-6 pt-2 pb-1 text-xs font-semibold ${
                  channel === "whatsapp" ? "bg-[#075E54] text-white" : "bg-[#17212b] text-white"
                }`}
              >
                <span>9:41 AM</span>
                <div className="flex items-center gap-1.5">
                  <Wifi className="h-3 w-3" />
                  <span className="text-[10px]">Jio 5G</span>
                  <div className="h-2 w-4 rounded-xs border border-white/80 p-0.5">
                    <div className="h-full w-full rounded-xs bg-white" />
                  </div>
                </div>
              </div>

              {/* Chat App Header */}
              <div
                className={`flex items-center justify-between px-4 py-2.5 shadow-md ${
                  channel === "whatsapp" ? "bg-[#075E54] text-white" : "bg-[#242f3d] text-white"
                }`}
              >
                <div className="flex items-center gap-2.5">
                  <div className="relative flex h-9 w-9 items-center justify-center rounded-full bg-emerald-500 font-bold text-white shadow-xs">
                    CR
                    <span className="absolute right-0 bottom-0 h-2.5 w-2.5 rounded-full border border-white bg-emerald-300" />
                  </div>
                  <div>
                    <h3 className="flex items-center gap-1 text-sm font-bold">
                      CareRakho {channel === "whatsapp" ? "WhatsApp" : "Telegram"}
                      <span className="text-emerald-300">✓</span>
                    </h3>
                    <p className="text-[11px] text-teal-100/90">
                      online • {patientName}
                    </p>
                  </div>
                </div>

                <div className="flex items-center gap-1">
                  <button
                    type="button"
                    onClick={() => setChannel(channel === "whatsapp" ? "telegram" : "whatsapp")}
                    className="rounded-lg bg-black/20 px-2.5 py-1 text-[11px] font-bold text-white hover:bg-black/30"
                  >
                    Switch to {channel === "whatsapp" ? "Telegram" : "WhatsApp"}
                  </button>
                </div>
              </div>

              {/* Chat Message Scroll Area */}
              <div
                ref={chatScrollRef}
                className="flex-1 space-y-3 overflow-y-auto p-4 text-xs"
                style={{ maxHeight: "380px" }}
              >
                {chatMessages.map((msg) => (
                  <div
                    key={msg.id}
                    className={`flex ${msg.sender === "user" ? "justify-end" : "justify-start"}`}
                  >
                    <div
                      className={`max-w-[85%] rounded-2xl p-3 shadow-xs ${
                        msg.sender === "user"
                          ? channel === "whatsapp"
                            ? "rounded-tr-none bg-[#d9fdd3] text-slate-900"
                            : "rounded-tr-none bg-[#2b5278] text-white"
                          : channel === "whatsapp"
                            ? "rounded-tl-none bg-white text-slate-900 ring-1 ring-slate-200/50"
                            : "rounded-tl-none bg-[#182533] text-slate-100 ring-1 ring-slate-700/50"
                      }`}
                    >
                      {msg.type === "voice_note" && (
                        <div className="mb-1.5 flex items-center gap-2 rounded-lg bg-black/5 px-2 py-1 text-[11px] font-semibold">
                          <Mic className="h-3.5 w-3.5 text-teal-600" />
                          <span>Voice Note Transcript</span>
                        </div>
                      )}

                      {msg.type === "rx_photo" && (
                        <div className="mb-1.5 flex items-center gap-2 rounded-lg bg-emerald-100 px-2 py-1 text-[11px] font-bold text-emerald-900">
                          <FileUp className="h-3.5 w-3.5" />
                          <span>Prescription Photo Uploaded</span>
                        </div>
                      )}

                      <p className="whitespace-pre-line leading-relaxed">{msg.text}</p>

                      {msg.pinCode && (
                        <div className="mt-2.5 flex items-center justify-between rounded-xl bg-teal-50 p-2 text-xs font-bold text-teal-950 ring-1 ring-teal-200">
                          <span>Web Login PIN: 🔑 {msg.pinCode}</span>
                          {onOpenAuthModal && (
                            <button
                              type="button"
                              onClick={onOpenAuthModal}
                              className="rounded-lg bg-teal-700 px-2 py-1 text-[10px] text-white hover:bg-teal-800"
                            >
                              Sign In With PIN →
                            </button>
                          )}
                        </div>
                      )}

                      <div className="mt-1 flex items-center justify-end gap-1 text-[10px] text-slate-400">
                        <span>{msg.time}</span>
                        {msg.sender === "user" && (
                          <CheckCheck className="h-3 w-3 text-sky-500" />
                        )}
                      </div>
                    </div>
                  </div>
                ))}
              </div>

              {/* Chat Input Bar */}
              <div
                className={`border-t p-2.5 ${
                  channel === "whatsapp" ? "border-slate-200 bg-[#f0f2f5]" : "border-slate-800 bg-[#17212b]"
                }`}
              >
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    void handleSendText(messageText, false);
                  }}
                  className="flex items-center gap-2"
                >
                  <label
                    title="Send Rx Photo"
                    className="flex h-9 w-9 cursor-pointer items-center justify-center rounded-full bg-white text-slate-600 shadow-xs hover:bg-slate-100"
                  >
                    <FileUp className="h-4 w-4" />
                    <input
                      type="file"
                      accept="image/*,.pdf"
                      onChange={handleRxUpload}
                      className="hidden"
                    />
                  </label>

                  <input
                    type="text"
                    value={messageText}
                    onChange={(e) => setMessageText(e.target.value)}
                    placeholder={
                      channel === "whatsapp"
                        ? "Message or query on WhatsApp..."
                        : "Message or query on Telegram..."
                    }
                    className="flex h-9 min-h-0 w-full min-w-0 flex-1 rounded-full border border-slate-300 bg-white px-3.5 py-2 text-xs text-slate-900 placeholder:text-slate-400 focus:border-teal-600 focus:outline-none focus:ring-2 focus:ring-teal-600/20"
                  />

                  <button
                    type="submit"
                    disabled={busy || !messageText.trim()}
                    className="flex h-9 w-9 items-center justify-center rounded-full bg-teal-700 text-white shadow-xs hover:bg-teal-800 disabled:opacity-50"
                  >
                    <Send className="h-4 w-4" />
                  </button>
                  <button
                    type="button"
                    title="Send Voice Note"
                    disabled={busy || !messageText.trim()}
                    onClick={() => handleSendText(messageText, true)}
                    className="flex h-9 w-9 items-center justify-center rounded-full bg-emerald-600 text-white shadow-xs hover:bg-emerald-700 disabled:opacity-50"
                  >
                    <Mic className="h-4 w-4" />
                  </button>
                </form>
              </div>

              {/* Incoming Voice Call Screen Overlay */}
              {incomingCall.active && (
                <div className="absolute inset-0 z-50 flex flex-col justify-between bg-gradient-to-b from-slate-900 via-slate-950 to-slate-900 p-6 text-white">
                  <div className="flex flex-col items-center pt-8 text-center">
                    <span className="text-xs font-semibold uppercase tracking-wider text-emerald-400">
                      {incomingCall.answered
                        ? `Call in progress (${incomingCall.callSeconds}s)`
                        : "Incoming Automated Health Call..."}
                    </span>

                    <div className="relative mt-6 flex h-24 w-24 items-center justify-center rounded-full bg-gradient-to-tr from-emerald-600 to-teal-400 text-white shadow-2xl animate-call-wave">
                      <PhoneCall className="h-10 w-10 animate-pulse" />
                    </div>

                    <h2 className="mt-4 text-xl font-bold">{incomingCall.callerName}</h2>
                    <p className="mt-1 text-xs text-slate-300">CareRakho Escalation Engine</p>

                    <div className="mt-6 rounded-2xl bg-white/10 p-3 text-xs text-slate-200 backdrop-blur-md">
                      <p className="font-semibold text-emerald-300">Automated TwiML Script:</p>
                      <p className="mt-1 italic">&ldquo;{incomingCall.script}&rdquo;</p>
                    </div>
                  </div>

                  <div className="flex items-center justify-around pb-6">
                    {!incomingCall.answered ? (
                      <>
                        <button
                          type="button"
                          onClick={answerCall}
                          className="flex h-16 w-16 items-center justify-center rounded-full bg-emerald-600 text-white shadow-xl hover:bg-emerald-500"
                        >
                          <PhoneIncoming className="h-7 w-7" />
                        </button>
                        <button
                          type="button"
                          onClick={endCall}
                          className="flex h-16 w-16 items-center justify-center rounded-full bg-rose-600 text-white shadow-xl hover:bg-rose-500"
                        >
                          <PhoneOff className="h-7 w-7" />
                        </button>
                      </>
                    ) : (
                      <div className="flex w-full flex-col items-center gap-3">
                        <button
                          type="button"
                          onClick={() => {
                            void handleSendText("Haan, dawai le li (Confirmed over call)");
                            endCall();
                          }}
                          className="w-full rounded-2xl bg-emerald-600 py-3 text-sm font-bold text-white shadow-md hover:bg-emerald-500"
                        >
                          Press 1: Confirm Medicine Taken ✓
                        </button>
                        <button
                          type="button"
                          onClick={endCall}
                          className="flex h-12 w-12 items-center justify-center rounded-full bg-rose-600 text-white hover:bg-rose-500"
                        >
                          <PhoneOff className="h-5 w-5" />
                        </button>
                      </div>
                    )}
                  </div>
                </div>
              )}
            </div>
          </div>
        </div>

        {/* Right Column: Linked Handles, Bot Commands & Escalation Triggers (5 cols) */}
        <div className="space-y-4 lg:col-span-5">
          {/* 0. Link / Unlink Real Telegram & WhatsApp Numbers */}
          <section className="rounded-3xl border border-sky-200/80 bg-gradient-to-br from-sky-50/70 to-white p-4 shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2 text-sky-950">
                <Link2 className="h-4 w-4 text-sky-700" />
                <h3 className="text-sm font-bold">Linked Telegram &amp; WhatsApp</h3>
              </div>
              <div className="flex items-center gap-1.5">
                {onRefresh && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={async () => {
                      setBusy(true);
                      try {
                        await onRefresh();
                      } finally {
                        setBusy(false);
                      }
                    }}
                    title="Refresh linked channels & bot log"
                    className="inline-flex min-h-[34px] items-center gap-1 rounded-xl border border-sky-200 bg-white px-2.5 text-xs font-bold text-sky-900 hover:bg-sky-50 disabled:opacity-50"
                  >
                    <RefreshCw className="h-3.5 w-3.5" /> Refresh
                  </button>
                )}
                {onGenerateLinkCode && selectedProfileId && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={async () => {
                      setLinkError(null);
                      setBusy(true);
                      try {
                        const res = await onGenerateLinkCode(selectedProfileId);
                        if (res.error) {
                          setLinkError(res.error);
                        } else {
                          if (res.command) setLinkCommand(res.command);
                          setLinkDeepLink(res.deep_link || null);
                        }
                      } finally {
                        setBusy(false);
                      }
                    }}
                    className="inline-flex min-h-[34px] items-center gap-1 rounded-xl bg-sky-700 px-3 text-xs font-bold text-white shadow-xs hover:bg-sky-800 disabled:opacity-50"
                  >
                    <Link2 className="h-3.5 w-3.5" /> Link Telegram
                  </button>
                )}
              </div>
            </div>

            <p className="mt-1 text-xs text-slate-600">
              Bind your personal Telegram chat to <strong>{patientName}</strong>, or unlink a number from old profiles anytime.
            </p>

            {channelsMeta?.telegram_bot_username && !linkCommand && (
              <a
                href={`https://t.me/${channelsMeta.telegram_bot_username}`}
                target="_blank"
                rel="noopener noreferrer"
                className="mt-2.5 inline-flex min-h-[38px] w-full items-center justify-center gap-1.5 rounded-xl border border-sky-300 bg-white px-3 text-xs font-bold text-sky-800 shadow-2xs transition hover:bg-sky-50"
              >
                <ExternalLink className="h-3.5 w-3.5" /> Open @{channelsMeta.telegram_bot_username} in Telegram
              </a>
            )}

            {linkCommand && (
              <div className="mt-2.5 space-y-2 rounded-xl border border-sky-300 bg-sky-50 px-3 py-2.5 text-xs text-sky-950">
                {linkDeepLink && (
                  <a
                    href={linkDeepLink}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex min-h-[38px] w-full items-center justify-center gap-1.5 rounded-xl bg-sky-600 px-3 text-xs font-bold text-white shadow-xs transition hover:bg-sky-700"
                  >
                    <ExternalLink className="h-3.5 w-3.5" /> Open Telegram Bot &amp; Link in 1 Tap
                  </a>
                )}
                <div className="flex items-center justify-between gap-2">
                  <div>
                    <span className="font-semibold">Or paste in Telegram Bot:</span>{" "}
                    <code className="rounded bg-white px-1.5 py-0.5 font-mono font-bold text-sky-900">
                      {linkCommand}
                    </code>
                  </div>
                  <button
                    type="button"
                    onClick={async () => {
                      try {
                        await navigator.clipboard?.writeText(linkCommand);
                        setLinkCopied(true);
                        setTimeout(() => setLinkCopied(false), 2000);
                      } catch {
                        // Clipboard blocked on non-HTTPS context
                      }
                    }}
                    className="inline-flex items-center gap-1 rounded-lg bg-sky-700 px-2 py-1 text-[11px] font-bold text-white"
                  >
                    {linkCopied ? <Check className="h-3 w-3" /> : <Copy className="h-3 w-3" />}
                    {linkCopied ? "Copied" : "Copy"}
                  </button>
                </div>
              </div>
            )}

            {linkError && (
              <p className="mt-2 text-xs font-semibold text-rose-700">{linkError}</p>
            )}

            <div className="mt-3 space-y-2">
              {channelLinks.map((lk) => (
                <div
                  key={lk.id}
                  className="flex items-center justify-between gap-2 rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs"
                >
                  <div className="min-w-0">
                    <div className="flex items-center gap-1.5">
                      <span
                        className={`rounded-full px-2 py-0.5 text-[10px] font-bold uppercase ${
                          lk.channel === "telegram"
                            ? "bg-sky-100 text-sky-800"
                            : "bg-emerald-100 text-emerald-800"
                        }`}
                      >
                        {lk.channel}
                      </span>
                      <span className="truncate font-bold text-slate-900">
                        {lk.display_label}
                      </span>
                    </div>
                    <p className="mt-0.5 truncate text-[11px] text-slate-500">
                      Profile: {lk.care_profile_name}
                    </p>
                  </div>
                  {onUnlinkChannel && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={async () => {
                        setBusy(true);
                        try {
                          await onUnlinkChannel(lk.id);
                        } finally {
                          setBusy(false);
                        }
                      }}
                      className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-rose-200 bg-rose-50 px-2.5 py-1 text-[11px] font-bold text-rose-800 hover:bg-rose-100"
                    >
                      <Unlink className="h-3 w-3" /> Unlink
                    </button>
                  )}
                </div>
              ))}
              {channelLinks.length === 0 && (
                <p className="rounded-xl border border-dashed border-slate-300 bg-slate-50/70 px-3 py-2.5 text-center text-[11px] text-slate-500">
                  No Telegram or WhatsApp handle linked yet. Click &ldquo;Link Telegram&rdquo; above or send <code className="font-bold">/start</code> to the bot.
                </p>
              )}
            </div>
            <p className="mt-2 text-[11px] text-slate-500">
              Tip: You can also type <code className="font-bold">/unlink</code> directly inside your Telegram chat to detach anytime.
            </p>
          </section>

          {/* 1. Fast Chat-First Onboarding & PIN Testing */}
          <section className="rounded-3xl border border-teal-200/80 bg-white p-4 shadow-sm">
            <div className="flex items-center justify-between">
              <span className="text-xs font-bold uppercase tracking-wider text-teal-800">
                1-Tap Fast Test Scenarios
              </span>
              <span className="inline-flex items-center gap-1 rounded-full border border-slate-300 bg-transparent px-2.5 py-0.5 text-[10px] font-bold text-slate-700">
                Zero-Key Sim
              </span>
            </div>
            <p className="mt-1 text-xs text-slate-600">
              Test how new patients register, query meds, and log in directly over WhatsApp/Telegram:
            </p>

            <div className="mt-3 flex flex-wrap gap-2">
              <button
                type="button"
                disabled={busy}
                onClick={() =>
                  handleSendText("Namaste, mera naya account create karo aur dawai batao")
                }
                className="inline-flex min-h-[38px] items-center justify-center gap-1.5 rounded-xl border border-teal-300 bg-teal-50 px-3 text-xs font-bold text-teal-900 transition hover:bg-teal-100 disabled:pointer-events-none disabled:opacity-50"
              >
                <Sparkles className="h-3.5 w-3.5" /> 1. Auto-Register User
              </button>

              <button
                type="button"
                disabled={busy}
                onClick={() => handleSendText("LOGIN CODE")}
                className="inline-flex min-h-[38px] items-center justify-center gap-1.5 rounded-xl border border-emerald-300 bg-emerald-50 px-3 text-xs font-bold text-emerald-900 transition hover:bg-emerald-100 disabled:pointer-events-none disabled:opacity-50"
              >
                🔑 2. Request Web PIN
              </button>

              <button
                type="button"
                disabled={busy}
                onClick={() => handleSendText("Aaj kaunsi dawai leni hai?")}
                className="inline-flex min-h-[38px] items-center justify-center gap-1.5 rounded-xl border border-slate-300 bg-white px-3 text-xs font-bold text-slate-800 transition hover:bg-slate-100 disabled:pointer-events-none disabled:opacity-50"
              >
                💊 &ldquo;Aaj kaunsi dawai?&rdquo;
              </button>

              <button
                type="button"
                disabled={busy}
                onClick={() => handleSendText("Abhi khana khalu?")}
                className="inline-flex min-h-[38px] items-center justify-center gap-1.5 rounded-xl border border-slate-300 bg-white px-3 text-xs font-bold text-slate-800 transition hover:bg-slate-100 disabled:pointer-events-none disabled:opacity-50"
              >
                🍲 &ldquo;Abhi khana khalu?&rdquo;
              </button>

              <button
                type="button"
                disabled={busy}
                onClick={() => handleSendText("Haan subah ki dawai le li")}
                className="inline-flex min-h-[38px] items-center justify-center gap-1.5 rounded-xl border border-slate-300 bg-white px-3 text-xs font-bold text-slate-800 transition hover:bg-slate-100 disabled:pointer-events-none disabled:opacity-50"
              >
                ✓ &ldquo;Haan, le li&rdquo;
              </button>
            </div>
          </section>

          {/* 2. Automated Reminder & Voice Call Escalation Workflow */}
          <section className="rounded-3xl border border-amber-200/80 bg-gradient-to-br from-amber-50/60 to-white p-4 shadow-sm">
            <div className="flex items-center gap-2 text-amber-950">
              <PhoneForwarded className="h-5 w-5 text-amber-700" />
              <h3 className="text-sm font-bold">2-Stage Dose Reminder & Escalation</h3>
            </div>
            <p className="mt-1 text-xs text-amber-900">
              When a scheduled dose is due, Step 1 dispatches a WhatsApp/Telegram reminder. If ignored or
              unapproved, Step 2 triggers an automated bilingual Phone Call to the patient or family.
            </p>

            <div className="mt-3 flex flex-col gap-2 sm:flex-row">
              <button
                type="button"
                disabled={busy}
                onClick={() => triggerReminderOrEscalate(false)}
                className="inline-flex min-h-[38px] flex-1 items-center justify-center gap-1.5 rounded-xl border border-amber-300 bg-white px-3 text-xs font-bold text-amber-900 transition hover:bg-amber-100 disabled:pointer-events-none disabled:opacity-50"
              >
                Step 1: Send {channel} Reminder
              </button>

              <button
                type="button"
                disabled={busy}
                onClick={() => triggerReminderOrEscalate(true)}
                className="inline-flex min-h-[38px] flex-1 items-center justify-center gap-1.5 rounded-xl bg-rose-600 px-3 text-xs font-bold text-white shadow-sm transition hover:bg-rose-700 disabled:pointer-events-none disabled:opacity-50"
              >
                <PhoneCall className="h-3.5 w-3.5" /> Step 2: Simulate Call Escalation
              </button>
            </div>
          </section>

          {/* 3. Caretaker Sync Notice */}
          <div className="rounded-2xl border border-slate-200 bg-slate-50 p-3.5 text-xs text-slate-600">
            <p className="font-bold text-slate-900">
              🛡️ Caretaker Sync & Audit Guarantee
            </p>
            <p className="mt-1">
              Every message sent over WhatsApp, voice note uploaded on Telegram, and phone call placed
              is recorded with immutable timestamp and clinical intent for caregiver review.
            </p>
          </div>
        </div>
      </div>

      {/* Caretaker Cross-Channel Sync History */}
      <section className="rounded-3xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6">
        <div className="flex flex-col space-y-1">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <ShieldAlert className="h-5 w-5 text-teal-700" />
              <h2 className="text-lg font-bold tracking-tight text-slate-900">
                Caretaker Live Channel Log — {patientName}
              </h2>
            </div>
            <span className="text-xs font-semibold text-slate-500">
              {channelEvents.length} events logged
            </span>
          </div>
          <p className="text-sm text-slate-600">
            Every WhatsApp message, Telegram voice note, Rx upload, and automated phone call synced here in real-time.
          </p>
        </div>

        <div className="mt-4 space-y-2.5">
          {channelEvents.map((ev) => (
            <div
              key={ev.id}
              className="flex flex-col justify-between gap-2 rounded-2xl border border-slate-200/80 bg-white p-3.5 text-sm shadow-2xs transition hover:shadow-xs"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <span
                    className={`inline-flex items-center gap-1 rounded-full px-3 py-1 text-xs font-bold ${
                      ev.channel === "voice_call"
                        ? "bg-rose-100 text-rose-800"
                        : ev.channel === "whatsapp"
                          ? "bg-emerald-100 text-emerald-800"
                          : "bg-teal-100 text-teal-900"
                    }`}
                  >
                    {ev.channel.replace("_", " ")}
                  </span>
                  <span className="inline-flex items-center gap-1 rounded-full bg-slate-100 px-3 py-1 text-xs font-bold capitalize text-slate-700">
                    {ev.message_type.replace("_", " ")}
                  </span>
                  {ev.escalation_level >= 2 && (
                    <span className="inline-flex items-center gap-1 rounded-full bg-amber-100 px-3 py-1 text-xs font-bold text-amber-900">
                      Auto-Call Escalated 📞
                    </span>
                  )}
                </div>
                <span className="text-xs text-slate-400">
                  {new Date(ev.created_at).toLocaleTimeString([], {
                    hour: "2-digit",
                    minute: "2-digit",
                  })}
                </span>
              </div>

              {ev.inbound_text && (
                <p className="mt-1 text-xs font-semibold text-slate-800">
                  <span className="text-slate-500 font-normal">Patient ({ev.sender_handle}):</span> &ldquo;
                  {ev.inbound_text}&rdquo;
                </p>
              )}

              {ev.response_text && (
                <p className="mt-0.5 text-xs text-slate-600 bg-slate-50 rounded-xl p-2 border border-slate-100">
                  <span className="text-teal-700 font-bold">CareRakho Bot:</span> {ev.response_text}
                </p>
              )}
            </div>
          ))}

          {channelEvents.length === 0 && (
            <div className="rounded-2xl border border-dashed border-slate-300 p-6 text-center text-sm text-slate-500">
              No WhatsApp, Telegram, or Call events recorded yet. Send a test message or trigger a reminder above!
            </div>
          )}
        </div>
      </section>
    </div>
  );
}
