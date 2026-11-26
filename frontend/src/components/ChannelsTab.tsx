"use client";

import { useState } from "react";
import { Bot, FileUp, MessageSquare, PhoneCall, Send, ShieldAlert, Webhook } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import type { AppLanguage, ChannelEventItem, SystemStatus } from "@/lib/types";

interface ChannelsTabProps {
  language: AppLanguage;
  patientName: string;
  channelEvents: ChannelEventItem[];
  systemStatus: SystemStatus | null;
  onSimulateMessage: (payload: {
    channel: "whatsapp" | "telegram";
    message_type: "text" | "voice_note" | "rx_photo";
    text?: string;
    file?: File;
  }) => Promise<{ reply_hi?: string; reply_en?: string; error?: string }>;
  onDispatchReminder: (payload: {
    channel: "whatsapp" | "telegram";
    simulate_unanswered: boolean;
  }) => Promise<{ status?: string; reminder_text?: string; call_script?: string; error?: string }>;
}

const BOT_EXAMPLES = [
  "Aaj kaunsi dawai leni hai?",
  "Abhi khana khalu?",
  "Haan, subah ki dawai le li",
  "Acidity ho toh kya karu?",
  "Chakkar aa rahe hain",
];

export function ChannelsTab({
  language,
  patientName,
  channelEvents,
  systemStatus,
  onSimulateMessage,
  onDispatchReminder,
}: ChannelsTabProps) {
  const [channel, setChannel] = useState<"whatsapp" | "telegram">("whatsapp");
  const [messageText, setMessageText] = useState("");
  const [botReply, setBotReply] = useState<string | null>(null);
  const [callBanner, setCallBanner] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const channelsMeta = systemStatus?.ai.channels;

  async function handleSendText(textToSend: string, asVoiceNote = false) {
    const clean = textToSend.trim();
    if (!clean || busy) return;
    setBusy(true);
    try {
      const res = await onSimulateMessage({
        channel,
        message_type: asVoiceNote ? "voice_note" : "text",
        text: clean,
      });
      if (res.error) {
        setBotReply(res.error);
      } else {
        setBotReply(language === "en" ? res.reply_en || res.reply_hi || "" : res.reply_hi || res.reply_en || "");
      }
      setMessageText("");
    } finally {
      setBusy(false);
    }
  }

  async function handleRxPhotoUpload(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file || busy) return;
    setBusy(true);
    try {
      const res = await onSimulateMessage({
        channel,
        message_type: "rx_photo",
        file,
      });
      setBotReply(res.error || (language === "en" ? res.reply_en || "" : res.reply_hi || ""));
    } finally {
      setBusy(false);
      e.target.value = "";
    }
  }

  async function handleReminderEscalation(escalateNow: boolean) {
    setBusy(true);
    setCallBanner(null);
    try {
      const res = await onDispatchReminder({ channel, simulate_unanswered: escalateNow });
      if (res.error) {
        setCallBanner(res.error);
      } else if (res.call_script) {
        setCallBanner(`Auto-Call Escalated: "${res.call_script}"`);
      } else {
        setCallBanner(res.reminder_text || "Reminder dispatched.");
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-6">
      {/* Omnichannel Bot + Call Controls */}
      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Bot className="h-6 w-6 text-teal-700" />
              <CardTitle>WhatsApp, Telegram & Auto-Call Hub</CardTitle>
            </div>
            <div className="flex flex-wrap gap-1.5">
              <Badge variant={channelsMeta?.whatsapp_live ? "success" : "secondary"}>
                WhatsApp: {channelsMeta?.whatsapp_live ? "Live API" : "Webhook Ready"}
              </Badge>
              <Badge variant={channelsMeta?.telegram_live ? "success" : "secondary"}>
                Telegram: {channelsMeta?.telegram_live ? "Live Bot" : "Webhook Ready"}
              </Badge>
              <Badge variant="default">MCP Bridge: Active</Badge>
            </div>
          </div>
          <CardDescription>
            Patients use WhatsApp/Telegram (text, voice notes, Rx photos) with zero app learning curve.
            Unapproved reminders escalate automatically to an automated phone call, and every event syncs
            to {patientName}&apos;s Caretaker dashboard.
          </CardDescription>
        </CardHeader>

        {/* Channel Toggle */}
        <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
          <div className="inline-flex rounded-xl border border-slate-200 bg-slate-100 p-1 text-xs font-bold">
            {(["whatsapp", "telegram"] as const).map((ch) => (
              <button
                key={ch}
                type="button"
                onClick={() => setChannel(ch)}
                className={`rounded-lg px-3.5 py-1.5 capitalize ${
                  channel === ch ? "bg-white text-teal-800 shadow-sm" : "text-slate-600"
                }`}
              >
                {ch}
              </button>
            ))}
          </div>

          <label className="inline-flex min-h-[42px] cursor-pointer items-center gap-2 rounded-xl border border-teal-700 bg-white px-3.5 text-sm font-semibold text-teal-800 hover:bg-teal-50">
            <FileUp className="h-4 w-4" /> Send Rx Photo via {channel === "whatsapp" ? "WhatsApp" : "Telegram"}
            <input type="file" accept="image/*,.pdf" onChange={handleRxPhotoUpload} className="hidden" />
          </label>
        </div>

        {/* Message / Voice-Note Simulator */}
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void handleSendText(messageText, false);
          }}
          className="mt-4 flex flex-col gap-2 sm:flex-row"
        >
          <Input
            type="text"
            value={messageText}
            onChange={(e) => setMessageText(e.target.value)}
            placeholder={`Send ${channel} message or voice-note text for ${patientName}...`}
            className="flex-1"
          />
          <div className="flex gap-2">
            <Button type="submit" disabled={busy || !messageText.trim()} className="flex-1 sm:flex-initial">
              <Send className="h-4 w-4" /> Text Reply
            </Button>
            <Button
              type="button"
              variant="secondary"
              disabled={busy || !messageText.trim()}
              onClick={() => handleSendText(messageText, true)}
              className="flex-1 sm:flex-initial"
            >
              Voice Note
            </Button>
          </div>
        </form>

        <div className="mt-3 flex flex-wrap gap-2">
          {BOT_EXAMPLES.map((ex) => (
            <button
              key={ex}
              type="button"
              disabled={busy}
              onClick={() => handleSendText(ex, false)}
              className="min-h-[38px] rounded-xl border border-slate-200 bg-slate-50 px-3 text-xs font-semibold text-slate-800 hover:bg-teal-50"
            >
              &ldquo;{ex}&rdquo;
            </button>
          ))}
        </div>

        {botReply && (
          <div className="mt-4 rounded-2xl border border-teal-200 bg-teal-50 p-3.5 text-sm text-teal-950">
            <span className="font-bold uppercase">{channel} Bot Reply:</span> {botReply}
          </div>
        )}

        {/* Stage 1 Reminder -> Stage 2 Auto-Call Escalation */}
        <div className="mt-5 rounded-2xl border border-amber-200 bg-amber-50/70 p-4">
          <p className="text-sm font-bold text-amber-950">
            Reminder & Unanswered Escalation Workflow
          </p>
          <p className="mt-0.5 text-xs text-amber-900">
            Step 1 sends a dose reminder message. If ignored/unapproved, Step 2 places an automated bilingual phone call and alerts CareCircle.
          </p>
          <div className="mt-3 flex flex-wrap gap-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={busy}
              onClick={() => handleReminderEscalation(false)}
            >
              <MessageSquare className="h-4 w-4" /> Step 1: Send {channel} Reminder
            </Button>
            <Button
              type="button"
              variant="destructive"
              size="sm"
              disabled={busy}
              onClick={() => handleReminderEscalation(true)}
            >
              <PhoneCall className="h-4 w-4" /> Step 2: Simulate Ignored → Auto-Call Patient
            </Button>
          </div>
          {callBanner && (
            <p className="mt-3 rounded-xl bg-white p-3 text-xs font-semibold text-slate-900 ring-1 ring-amber-300">
              {callBanner}
            </p>
          )}
        </div>
      </Card>

      {/* Caretaker Cross-Channel Sync History */}
      <Card>
        <CardHeader>
          <div className="flex items-center gap-2">
            <ShieldAlert className="h-5 w-5 text-teal-700" />
            <CardTitle className="text-lg">
              Caretaker Live Channel Log — {patientName}
            </CardTitle>
          </div>
          <CardDescription>
            Every WhatsApp message, Telegram voice note, Rx upload, and automated phone call tracked back here.
          </CardDescription>
        </CardHeader>

        <div className="mt-4 space-y-2.5">
          {channelEvents.map((ev) => (
            <div key={ev.id} className="rounded-2xl border border-slate-200 bg-slate-50/70 p-3.5 text-sm">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge variant={ev.channel === "voice_call" ? "destructive" : "default"}>
                    {ev.channel.replace("_", " ")}
                  </Badge>
                  <Badge variant="secondary">{ev.message_type}</Badge>
                  {ev.escalation_level >= 2 && <Badge variant="warning">Auto-Call Escalated</Badge>}
                </div>
                <span className="text-xs text-slate-500">
                  {new Date(ev.created_at).toLocaleTimeString()}
                </span>
              </div>
              {ev.inbound_text && (
                <p className="mt-2 font-semibold text-slate-900">Patient: {ev.inbound_text}</p>
              )}
              {ev.response_text && (
                <p className="mt-1 text-slate-700">Bot: {ev.response_text}</p>
              )}
            </div>
          ))}
          {channelEvents.length === 0 && (
            <p className="text-sm text-slate-500">
              No WhatsApp, Telegram, or Call events recorded yet. Test one above!
            </p>
          )}
        </div>
      </Card>

      {/* MCP & Webhook Integration Endpoints */}
      <Card>
        <CardHeader>
          <div className="flex items-center gap-2">
            <Webhook className="h-5 w-5 text-teal-700" />
            <CardTitle className="text-lg">MCP & Live Webhook Endpoints</CardTitle>
          </div>
          <CardDescription>
            Connect any Telegram `@BotFather` token, Meta WhatsApp Cloud number, Twilio Voice, or MCP agent directly:
          </CardDescription>
        </CardHeader>
        <div className="mt-3 grid gap-2 text-xs text-slate-700 sm:grid-cols-2">
          <div className="rounded-xl bg-slate-100 p-2.5 font-mono">POST /api/v1/channels/telegram/webhook</div>
          <div className="rounded-xl bg-slate-100 p-2.5 font-mono">POST /api/v1/channels/whatsapp/webhook</div>
          <div className="rounded-xl bg-slate-100 p-2.5 font-mono">GET /api/v1/mcp/tools</div>
          <div className="rounded-xl bg-slate-100 p-2.5 font-mono">POST /api/v1/mcp/call</div>
        </div>
      </Card>
    </div>
  );
}
