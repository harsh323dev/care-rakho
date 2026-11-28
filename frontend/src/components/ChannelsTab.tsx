"use client";

import { useEffect, useRef, useState } from "react";
import {
  Bell,
  BellRing,
  Bot,
  Check,
  CheckCheck,
  Copy,
  ExternalLink,
  FileUp,
  Link2,
  Mic,
  PhoneCall,
  RefreshCw,
  Send,
  ShieldCheck,
  Sparkles,
  Unlink,
  Wifi,
} from "lucide-react";
import { speakCareMessage } from "@/lib/careAlerts";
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
  emergencyContact?: string;
  notificationsEnabled?: boolean;
  channelEvents: ChannelEventItem[];
  channelLinks: ChannelLinkItem[];
  systemStatus: SystemStatus | null;
  onSimulateMessage: (payload: {
    channel: "telegram";
    message_type: "text" | "voice_note" | "rx_photo";
    text?: string;
    file?: File;
  }) => Promise<{ reply_hi?: string; reply_en?: string; error?: string; generated_pin?: string }>;
  onDispatchReminder: (payload: {
    channel: "telegram";
    simulate_unanswered: boolean;
    stage?: "pre_15m" | "platform_due" | "auto_call_30m" | "caretaker_call_60m";
  }) => Promise<{ status?: string; reminder_text?: string; call_script?: string; error?: string }>;
  onTriggerCareCall?: (customScript?: string) => void;
  onEnableNotifications?: () => Promise<void>;
  onGenerateLinkCode?: (
    careProfileId: string
  ) => Promise<{ link_code?: string; command?: string; deep_link?: string | null; error?: string }>;
  onUnlinkChannel?: (linkId: string) => Promise<void>;
  onRefresh?: () => Promise<void>;
  onOpenAuthModal?: () => void;
}

interface TelegramPreviewMessage {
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
  emergencyContact,
  notificationsEnabled = false,
  channelEvents,
  channelLinks,
  systemStatus,
  onSimulateMessage,
  onDispatchReminder,
  onTriggerCareCall,
  onEnableNotifications,
  onGenerateLinkCode,
  onUnlinkChannel,
  onRefresh,
  onOpenAuthModal,
}: ChannelsTabProps) {
  const [messageText, setMessageText] = useState("");
  const [busy, setBusy] = useState(false);
  const [linkCommand, setLinkCommand] = useState<string | null>(null);
  const [linkDeepLink, setLinkDeepLink] = useState<string | null>(null);
  const [linkCopied, setLinkCopied] = useState(false);
  const [linkError, setLinkError] = useState<string | null>(null);

  const [chatMessages, setChatMessages] = useState<TelegramPreviewMessage[]>([
    {
      id: "welcome-1",
      sender: "bot",
      text:
        "Namaste! 🙏 CareRakho Bot par aapka swagat hai. Yahan aap apni parchi ki photo bhej sakte hain ya pooch sakte hain: 'Aaj kaunsi dawai leni hai?'.",
      time: "9:41 AM",
      type: "text",
    },
  ]);

  const chatScrollRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (chatScrollRef.current) {
      chatScrollRef.current.scrollTop = chatScrollRef.current.scrollHeight;
    }
  }, [chatMessages]);

  async function handleSendText(textToSend: string, asVoice = false) {
    const clean = textToSend.trim();
    if (!clean || busy) return;
    setBusy(true);

    const nowStr = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    setChatMessages((prev) => [
      ...prev,
      {
        id: `user-${Date.now()}`,
        sender: "user",
        text: clean,
        time: nowStr,
        type: asVoice ? "voice_note" : "text",
      },
    ]);
    setMessageText("");

    try {
      const res = await onSimulateMessage({
        channel: "telegram",
        message_type: asVoice ? "voice_note" : "text",
        text: clean,
      });

      const replyBody =
        res.error ||
        (language === "en"
          ? res.reply_en || res.reply_hi || "Delivered."
          : res.reply_hi || res.reply_en || "Delivered.");

      setChatMessages((prev) => [
        ...prev,
        {
          id: `bot-${Date.now()}`,
          sender: "bot",
          text: replyBody,
          time: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
          type: res.generated_pin ? "pin" : asVoice ? "voice_note" : "text",
          pinCode: res.generated_pin,
        },
      ]);

      speakCareMessage(replyBody, language);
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
        channel: "telegram",
        message_type: "rx_photo",
        file,
      });
      const reply = res.error || (language === "en" ? res.reply_en || "" : res.reply_hi || "");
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
      speakCareMessage(reply, language);
    } finally {
      setBusy(false);
      e.target.value = "";
    }
  }

  async function triggerReminderOrCall(
    ringCareCallNow: boolean,
    explicitStage?: "pre_15m" | "platform_due" | "auto_call_30m" | "caretaker_call_60m"
  ) {
    setBusy(true);
    try {
      const res = await onDispatchReminder({
        channel: "telegram",
        simulate_unanswered: ringCareCallNow || explicitStage === "auto_call_30m",
        stage: explicitStage,
      });
      if (ringCareCallNow || explicitStage === "auto_call_30m") {
        onTriggerCareCall?.(res.call_script);
        return;
      }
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
      } else if (res.reminder_text) {
        setChatMessages((prev) => [
          ...prev,
          {
            id: `bot-rem-${Date.now()}`,
            sender: "bot",
            text: res.reminder_text || "",
            time: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
            type: "text",
          },
        ]);
        speakCareMessage(res.reminder_text, language);
      }
    } finally {
      setBusy(false);
    }
  }

  const channelsMeta = systemStatus?.ai.channels;

  return (
    <div className="space-y-6">
      {/* Header Banner */}
      <section className="rounded-3xl border border-teal-200/80 bg-gradient-to-r from-teal-500/10 via-sky-500/5 to-teal-500/10 p-5 shadow-sm sm:p-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <div className="flex h-11 w-11 items-center justify-center rounded-2xl bg-teal-700 text-white shadow-md shadow-teal-700/20">
              <Bot className="h-6 w-6" />
            </div>
            <div>
              <h2 className="text-xl font-extrabold tracking-tight text-slate-900">
                Telegram Bot, Notifications &amp; Free Care Call
              </h2>
              <p className="text-xs text-slate-600">
                Simple daily reminders for parents right inside Telegram, browser notifications, and spoken voice calls.
              </p>
            </div>
          </div>

          <div className="flex flex-wrap gap-1.5">
            <span
              className={`inline-flex items-center gap-1 rounded-full px-3 py-1 text-xs font-bold ${
                channelsMeta?.telegram_live
                  ? "bg-emerald-100 text-emerald-800"
                  : "bg-sky-100 text-sky-900"
              }`}
            >
              Telegram: {channelsMeta?.telegram_live ? "Connected" : "Ready to Link"}
            </span>
            <span className="inline-flex items-center gap-1 rounded-full bg-teal-100 px-3 py-1 text-xs font-bold text-teal-900">
              Care Call: Free Voice Ring
            </span>
            <span
              className={`inline-flex items-center gap-1 rounded-full px-3 py-1 text-xs font-bold ${
                notificationsEnabled
                  ? "bg-emerald-100 text-emerald-800"
                  : "bg-amber-100 text-amber-900"
              }`}
            >
              Notifications: {notificationsEnabled ? "On" : "Tap to Enable"}
            </span>
          </div>
        </div>
      </section>

      {/* Main Grid: Telegram Bot Companion Preview + Controls */}
      <div className="grid gap-6 lg:grid-cols-12">
        {/* Left Column: Telegram Chat Frame */}
        <div className="lg:col-span-7">
          <div className="mx-auto max-w-md rounded-[38px] border-8 border-slate-900 bg-slate-900 p-2 shadow-2xl">
            <div className="tg-wallpaper relative flex min-h-[540px] flex-col overflow-hidden rounded-[28px] text-white">
              {/* Phone Status Bar */}
              <div className="flex items-center justify-between bg-[#17212b] px-6 pt-2 pb-1 text-xs font-semibold text-white">
                <span>CareRakho Bot</span>
                <div className="flex items-center gap-1.5">
                  <Wifi className="h-3 w-3" />
                  <span className="text-[10px]">Telegram</span>
                </div>
              </div>

              {/* Bot Header */}
              <div className="flex items-center justify-between bg-[#242f3d] px-4 py-2.5 text-white shadow-md">
                <div className="flex items-center gap-2.5">
                  <div className="relative flex h-9 w-9 items-center justify-center rounded-full bg-sky-500 font-bold text-white shadow-xs">
                    CR
                    <span className="absolute right-0 bottom-0 h-2.5 w-2.5 rounded-full border border-white bg-emerald-300" />
                  </div>
                  <div>
                    <h3 className="flex items-center gap-1 text-sm font-bold">
                      CareRakho Telegram Bot
                      <span className="text-sky-300">✓</span>
                    </h3>
                    <p className="text-[11px] text-teal-100/90">
                      online • {patientName}
                    </p>
                  </div>
                </div>

                {channelsMeta?.telegram_bot_username && (
                  <a
                    href={`https://t.me/${channelsMeta.telegram_bot_username}`}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-1 rounded-lg bg-sky-600 px-2.5 py-1 text-[11px] font-bold text-white hover:bg-sky-500"
                  >
                    <ExternalLink className="h-3 w-3" /> Open Bot
                  </a>
                )}
              </div>

              {/* Chat Messages */}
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
                          ? "rounded-tr-none bg-[#2b5278] text-white"
                          : "rounded-tl-none bg-[#182533] text-slate-100 ring-1 ring-slate-700/50"
                      }`}
                    >
                      {msg.type === "voice_note" && (
                        <div className="mb-1.5 flex items-center gap-2 rounded-lg bg-black/20 px-2 py-1 text-[11px] font-semibold">
                          <Mic className="h-3.5 w-3.5 text-sky-300" />
                          <span>Voice Message</span>
                        </div>
                      )}

                      {msg.type === "rx_photo" && (
                        <div className="mb-1.5 flex items-center gap-2 rounded-lg bg-emerald-900/50 px-2 py-1 text-[11px] font-bold text-emerald-200">
                          <FileUp className="h-3.5 w-3.5" />
                          <span>Prescription Photo Sent</span>
                        </div>
                      )}

                      <p className="whitespace-pre-line leading-relaxed">{msg.text}</p>

                      {msg.pinCode && (
                        <div className="mt-2.5 flex items-center justify-between rounded-xl bg-teal-950/70 p-2 text-xs font-bold text-teal-100 ring-1 ring-teal-500/40">
                          <span>Web Login PIN: 🔑 {msg.pinCode}</span>
                          {onOpenAuthModal && (
                            <button
                              type="button"
                              onClick={onOpenAuthModal}
                              className="rounded-lg bg-teal-600 px-2 py-1 text-[10px] text-white hover:bg-teal-500"
                            >
                              Sign In →
                            </button>
                          )}
                        </div>
                      )}

                      <div className="mt-1 flex items-center justify-end gap-1 text-[10px] text-slate-400">
                        <span>{msg.time}</span>
                        {msg.sender === "user" && <CheckCheck className="h-3 w-3 text-sky-400" />}
                      </div>
                    </div>
                  </div>
                ))}
              </div>

              {/* Chat Input Bar */}
              <div className="border-t border-slate-800 bg-[#17212b] p-2.5">
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    void handleSendText(messageText, false);
                  }}
                  className="flex items-center gap-2"
                >
                  <label
                    title="Send Prescription Photo"
                    className="flex h-9 w-9 cursor-pointer items-center justify-center rounded-full bg-white text-slate-700 shadow-xs hover:bg-slate-100"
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
                    placeholder="Ask CareRakho Bot (e.g. Aaj kaunsi dawai?)..."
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
                    title="Send as Spoken Query"
                    disabled={busy || !messageText.trim()}
                    onClick={() => handleSendText(messageText, true)}
                    className="flex h-9 w-9 items-center justify-center rounded-full bg-emerald-600 text-white shadow-xs hover:bg-emerald-700 disabled:opacity-50"
                  >
                    <Mic className="h-4 w-4" />
                  </button>
                </form>
              </div>
            </div>
          </div>
        </div>

        {/* Right Column: Telegram Link, Free Notifications, Free Care Call & Check-Ins */}
        <div className="space-y-4 lg:col-span-5">
          {/* 1. Link / Unlink Telegram */}
          <section className="rounded-3xl border border-sky-200/80 bg-gradient-to-br from-sky-50/70 to-white p-4 shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2 text-sky-950">
                <Link2 className="h-4 w-4 text-sky-700" />
                <h3 className="text-sm font-bold">Linked Telegram</h3>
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
              Connect Telegram to <strong>{patientName}</strong> so dose alerts and quick questions work without opening the website.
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
                        // Clipboard blocked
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

            {linkError && <p className="mt-2 text-xs font-semibold text-rose-700">{linkError}</p>}

            <div className="mt-3 space-y-2">
              {channelLinks.map((lk) => (
                <div
                  key={lk.id}
                  className="flex items-center justify-between gap-2 rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs"
                >
                  <div className="min-w-0">
                    <div className="flex items-center gap-1.5">
                      <span className="rounded-full bg-sky-100 px-2 py-0.5 text-[10px] font-bold uppercase text-sky-800">
                        {lk.channel}
                      </span>
                      <span className="truncate font-bold text-slate-900">{lk.display_label}</span>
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
                  No Telegram account linked yet. Click &ldquo;Link Telegram&rdquo; above or send{" "}
                  <code className="font-bold">/start</code> to the bot.
                </p>
              )}
            </div>
          </section>

          {/* 2. Free Daily Notifications & Free Care Call */}
          <section className="rounded-3xl border border-amber-200/80 bg-gradient-to-br from-amber-50/60 to-white p-4 shadow-sm">
            <div className="flex items-center gap-2 text-amber-950">
              <BellRing className="h-5 w-5 text-amber-700" />
              <h3 className="text-sm font-bold">Free Reminders &amp; Care Call</h3>
            </div>
            <p className="mt-1 text-xs text-amber-900">
              Get free browser dose notifications, send an instant Telegram alert, or ring a live
              bilingual voice Care Call on your device.
            </p>

            <div className="mt-3 flex flex-col gap-2">
              {onEnableNotifications && (
                <button
                  type="button"
                  onClick={() => void onEnableNotifications()}
                  className={`inline-flex min-h-[38px] items-center justify-center gap-1.5 rounded-xl px-3 text-xs font-bold transition ${
                    notificationsEnabled
                      ? "bg-emerald-100 text-emerald-900 hover:bg-emerald-200"
                      : "border border-amber-300 bg-white text-amber-900 hover:bg-amber-100"
                  }`}
                >
                  {notificationsEnabled ? (
                    <>
                      <BellRing className="h-3.5 w-3.5" /> Browser Dose Notifications Enabled ✓
                    </>
                  ) : (
                    <>
                      <Bell className="h-3.5 w-3.5" /> Enable Free Daily Notifications
                    </>
                  )}
                </button>
              )}

              <div className="flex flex-col gap-2 sm:flex-row">
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => triggerReminderOrCall(false, "pre_15m")}
                  className="inline-flex min-h-[38px] flex-1 items-center justify-center gap-1.5 rounded-xl border border-sky-300 bg-white px-3 text-xs font-bold text-sky-900 transition hover:bg-sky-50 disabled:pointer-events-none disabled:opacity-50"
                >
                  1. -15m Telegram Alert
                </button>

                <button
                  type="button"
                  disabled={busy}
                  onClick={() => triggerReminderOrCall(false, "platform_due")}
                  className="inline-flex min-h-[38px] flex-1 items-center justify-center gap-1.5 rounded-xl border border-amber-300 bg-white px-3 text-xs font-bold text-amber-900 transition hover:bg-amber-50 disabled:pointer-events-none disabled:opacity-50"
                >
                  2. Platform Due Alert
                </button>
              </div>

              <div className="flex flex-col gap-2 sm:flex-row">
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => triggerReminderOrCall(true, "auto_call_30m")}
                  className="inline-flex min-h-[38px] flex-1 items-center justify-center gap-1.5 rounded-xl bg-rose-600 px-3 text-xs font-bold text-white shadow-sm transition hover:bg-rose-700 disabled:pointer-events-none disabled:opacity-50"
                >
                  <PhoneCall className="h-3.5 w-3.5" /> 3. 30m Patient Call
                </button>

                <button
                  type="button"
                  disabled={busy}
                  onClick={() => triggerReminderOrCall(false, "caretaker_call_60m")}
                  className="inline-flex min-h-[38px] flex-1 items-center justify-center gap-1.5 rounded-xl border border-rose-300 bg-rose-50 px-3 text-xs font-bold text-rose-900 transition hover:bg-rose-100 disabled:pointer-events-none disabled:opacity-50"
                >
                  4. 60m Escalate Caretaker
                </button>
              </div>

              {emergencyContact && (
                <a
                  href={`tel:${emergencyContact}`}
                  className="inline-flex min-h-[36px] items-center justify-center gap-1.5 rounded-xl border border-teal-300 bg-teal-50 px-3 text-xs font-bold text-teal-900 hover:bg-teal-100"
                >
                  <PhoneCall className="h-3.5 w-3.5" /> Direct Call Family ({emergencyContact})
                </a>
              )}
            </div>
          </section>

          {/* 3. Quick Questions */}
          <section className="rounded-3xl border border-teal-200/80 bg-white p-4 shadow-sm">
            <span className="text-xs font-bold uppercase tracking-wider text-teal-800">
              Quick Check-In Messages
            </span>
            <p className="mt-1 text-xs text-slate-600">
              Try these everyday commands to see how {patientName} checks medicines or confirms a dose:
            </p>

            <div className="mt-3 flex flex-wrap gap-2">
              <button
                type="button"
                disabled={busy}
                onClick={() => handleSendText("Aaj kaunsi dawai leni hai?")}
                className="inline-flex min-h-[36px] items-center justify-center gap-1 rounded-xl border border-slate-300 bg-white px-3 text-xs font-bold text-slate-800 transition hover:bg-slate-100 disabled:opacity-50"
              >
                💊 &ldquo;Aaj kaunsi dawai?&rdquo;
              </button>

              <button
                type="button"
                disabled={busy}
                onClick={() => handleSendText("Abhi khana khalu?")}
                className="inline-flex min-h-[36px] items-center justify-center gap-1 rounded-xl border border-slate-300 bg-white px-3 text-xs font-bold text-slate-800 transition hover:bg-slate-100 disabled:opacity-50"
              >
                🍲 &ldquo;Abhi khana khalu?&rdquo;
              </button>

              <button
                type="button"
                disabled={busy}
                onClick={() => handleSendText("Haan subah ki dawai le li")}
                className="inline-flex min-h-[36px] items-center justify-center gap-1 rounded-xl border border-slate-300 bg-white px-3 text-xs font-bold text-slate-800 transition hover:bg-slate-100 disabled:opacity-50"
              >
                ✓ &ldquo;Haan, le li&rdquo;
              </button>

              <button
                type="button"
                disabled={busy}
                onClick={() => handleSendText("LOGIN CODE")}
                className="inline-flex min-h-[36px] items-center justify-center gap-1 rounded-xl border border-emerald-300 bg-emerald-50 px-3 text-xs font-bold text-emerald-900 transition hover:bg-emerald-100 disabled:opacity-50"
              >
                <Sparkles className="h-3.5 w-3.5" /> Get Login PIN
              </button>

              <button
                type="button"
                disabled={busy}
                onClick={() => handleSendText("Aaj ka din bahut khush raha, bachon ke liye ek story!")}
                className="inline-flex min-h-[36px] items-center justify-center gap-1 rounded-xl border border-amber-300 bg-amber-50 px-3 text-xs font-bold text-amber-950 transition hover:bg-amber-100 disabled:opacity-50"
              >
                💛 Share Family Story
              </button>
            </div>
          </section>
        </div>
      </div>

      {/* Caregiver Reminder & Message History */}
      <section className="rounded-3xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <ShieldCheck className="h-5 w-5 text-teal-700" />
            <h2 className="text-lg font-bold tracking-tight text-slate-900">
              Recent Reminders &amp; Telegram Updates — {patientName}
            </h2>
          </div>
          <span className="text-xs font-semibold text-slate-500">
            {channelEvents.length} updates
          </span>
        </div>

        <div className="mt-4 space-y-2.5">
          {channelEvents
            .filter((ev) => ev.channel !== "whatsapp")
            .map((ev) => (
              <div
                key={ev.id}
                className="flex flex-col justify-between gap-2 rounded-2xl border border-slate-200/80 bg-white p-3.5 text-sm shadow-2xs"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span
                      className={`inline-flex items-center gap-1 rounded-full px-3 py-1 text-xs font-bold ${
                        ev.channel === "voice_call"
                          ? "bg-rose-100 text-rose-800"
                          : "bg-sky-100 text-sky-900"
                      }`}
                    >
                      {ev.channel === "voice_call" ? "Care Call" : "Telegram"}
                    </span>
                    <span className="inline-flex items-center gap-1 rounded-full bg-slate-100 px-3 py-1 text-xs font-bold capitalize text-slate-700">
                      {ev.message_type.replace("_", " ")}
                    </span>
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
                    <span className="font-normal text-slate-500">Message:</span> &ldquo;{ev.inbound_text}&rdquo;
                  </p>
                )}

                {ev.response_text && (
                  <p className="mt-0.5 rounded-xl border border-slate-100 bg-slate-50 p-2 text-xs text-slate-600">
                    <span className="font-bold text-teal-700">CareRakho:</span> {ev.response_text}
                  </p>
                )}
              </div>
            ))}

          {channelEvents.filter((ev) => ev.channel !== "whatsapp").length === 0 && (
            <div className="rounded-2xl border border-dashed border-slate-300 p-6 text-center text-sm text-slate-500">
              No reminders or Telegram messages yet. Send a Telegram message or try Ring Care Call above!
            </div>
          )}
        </div>
      </section>
    </div>
  );
}
