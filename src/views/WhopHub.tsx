import { useCallback, useEffect, useMemo, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { toast } from "sonner";
import {
  AlertTriangle,
  CheckCircle2,
  DollarSign,
  Link2,
  Pencil,
  Plug,
  Plus,
  RefreshCw,
  ShieldCheck,
  Timer,
  Trash2,
  Trophy,
  XCircle,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import type { Clip } from "@/types";

/* ───────────────────────── Types ───────────────────────── */

type SubmissionStatus = "pending_submit" | "submitted" | "verified" | "approved" | "rejected" | "paid";

interface WhopCampaign {
  id: string;
  brand_name: string;
  campaign_name: string;
  cpm_rate: number;
  budget_remaining: number;
  max_payout_per_clip: number;
  platforms: string[];
  required_hashtags: string[];
  submission_window_min: number;
  min_duration_s: number;
  max_duration_s: number;
}

interface WhopSubmission {
  id: string;
  campaign_id: string;
  clip_id: string;
  clip_title?: string;
  platform: string;
  posted_url: string;
  status: SubmissionStatus;
  posted_at: string;
  deadline_at: string;
  views?: number;
  estimated_payout?: number;
}

interface ComplianceCheck {
  key: string;
  label: string;
  passed: boolean;
  warn?: boolean;
  detail?: string;
}

interface ComplianceResult {
  passed: boolean;
  checks: ComplianceCheck[];
}

interface CampaignDraft {
  id: string;
  brand_name: string;
  campaign_name: string;
  cpm_rate: string;
  budget_remaining: string;
  max_payout_per_clip: string;
  platforms: string;
  required_hashtags: string;
  submission_window_min: string;
  min_duration_s: string;
  max_duration_s: string;
}

/* ───────────────────── Runtime + local store ───────────────────── */

function isTauriRuntime(): boolean {
  return (
    typeof window !== "undefined" &&
    ("__TAURI_INTERNALS__" in window || "__TAURI__" in window)
  );
}

async function call<T>(cmd: string, args?: Record<string, unknown>): Promise<T> {
  if (!isTauriRuntime()) throw new Error("Tauri runtime unavailable (browser preview)");
  return invoke<T>(cmd, args);
}

const LS_CAMPAIGNS = "gp_whop_campaigns_v1";
const LS_SUBMISSIONS = "gp_whop_submissions_v1";
const LS_SEEDED = "gp_whop_seeded_v1";

function lsRead<T>(key: string, fallback: T): T {
  try {
    const raw = window.localStorage.getItem(key);
    return raw ? (JSON.parse(raw) as T) : fallback;
  } catch {
    return fallback;
  }
}

function lsWrite(key: string, value: unknown) {
  try {
    window.localStorage.setItem(key, JSON.stringify(value));
  } catch {
    /* storage unavailable */
  }
}

function newId(prefix: string): string {
  return `${prefix}_${Date.now().toString(36)}${Math.random().toString(36).slice(2, 7)}`;
}

const SEED_CAMPAIGNS: Omit<WhopCampaign, "id">[] = [
  {
    brand_name: "Rift Legends",
    campaign_name: "Pentakill Clip Rewards",
    cpm_rate: 2.5,
    budget_remaining: 4200,
    max_payout_per_clip: 150,
    platforms: ["tiktok", "youtube_shorts", "instagram_reels"],
    required_hashtags: ["#ad", "#riftlegends", "#gamingclips"],
    submission_window_min: 30,
    min_duration_s: 15,
    max_duration_s: 60,
  },
  {
    brand_name: "ClutchGG",
    campaign_name: "Meme Reaction Edits",
    cpm_rate: 1.8,
    budget_remaining: 1850,
    max_payout_per_clip: 90,
    platforms: ["tiktok", "instagram_reels"],
    required_hashtags: ["#clutchgg", "#gamingmemes"],
    submission_window_min: 30,
    min_duration_s: 10,
    max_duration_s: 45,
  },
  {
    brand_name: "Streamline Energy",
    campaign_name: "Ranked Highlights Challenge",
    cpm_rate: 3.2,
    budget_remaining: 7600,
    max_payout_per_clip: 250,
    platforms: ["youtube_shorts", "tiktok"],
    required_hashtags: ["#streamline", "#sponsored", "#ranked"],
    submission_window_min: 30,
    min_duration_s: 20,
    max_duration_s: 75,
  },
];

const DEMO_CLIPS: Pick<Clip, "id" | "title" | "duration_ms" | "game_id" | "transcript" | "edited_clip_path" | "clip_path" | "format_recommendation">[] = [
  {
    id: "demo-clip-1",
    title: "Quadra steal at Baron (demo)",
    duration_ms: 38000,
    game_id: "league",
    transcript: "no way he stole it",
    edited_clip_path: "demo/vertical_1080x1920.mp4",
    clip_path: null,
    format_recommendation: "vertical_9x16",
  },
  {
    id: "demo-clip-2",
    title: "PUBG last-circle clutch (demo)",
    duration_ms: 72000,
    game_id: "pubg",
    transcript: null,
    edited_clip_path: null,
    clip_path: "demo/landscape.mp4",
    format_recommendation: "landscape",
  },
];

/* ───────────────────── Normalizers ───────────────────── */

function toNum(v: unknown, fallback = 0): number {
  const n = typeof v === "number" ? v : Number(v);
  return Number.isFinite(n) ? n : fallback;
}

function toStrList(v: unknown): string[] {
  if (Array.isArray(v)) return v.map((x) => String(x).trim()).filter(Boolean);
  if (typeof v === "string") {
    const trimmed = v.trim();
    if (trimmed.startsWith("[")) {
      try {
        return toStrList(JSON.parse(trimmed));
      } catch {
        /* fall through */
      }
    }
    return trimmed.split(/[,\s]+/).filter(Boolean);
  }
  return [];
}

function normalizeCampaign(raw: unknown): WhopCampaign | null {
  if (!raw || typeof raw !== "object") return null;
  const r = raw as Record<string, unknown>;
  const id = String(r.id ?? "").trim();
  if (!id) return null;
  return {
    id,
    brand_name: String(r.brand_name ?? "Unknown Brand"),
    campaign_name: String(r.campaign_name ?? "Untitled Campaign"),
    cpm_rate: toNum(r.cpm_rate),
    budget_remaining: toNum(r.budget_remaining),
    max_payout_per_clip: toNum(r.max_payout_per_clip),
    platforms: toStrList(r.platforms),
    required_hashtags: toStrList(r.required_hashtags),
    submission_window_min: toNum(r.submission_window_min, 30) || 30,
    min_duration_s: toNum(r.min_duration_s, 15),
    max_duration_s: toNum(r.max_duration_s, 60),
  };
}

const STATUS_VALUES: SubmissionStatus[] = ["pending_submit", "submitted", "verified", "approved", "rejected", "paid"];

function normalizeSubmission(raw: unknown, campaigns: WhopCampaign[]): WhopSubmission | null {
  if (!raw || typeof raw !== "object") return null;
  const r = raw as Record<string, unknown>;
  const id = String(r.id ?? "").trim();
  if (!id) return null;
  const campaignId = String(r.campaign_id ?? "");
  const campaign = campaigns.find((c) => c.id === campaignId);
  const postedAt = String(r.posted_at ?? r.created_at ?? new Date().toISOString());
  const windowMin = campaign?.submission_window_min ?? 30;
  const deadline =
    typeof r.deadline_at === "string" && r.deadline_at
      ? r.deadline_at
      : new Date(new Date(postedAt).getTime() + windowMin * 60_000).toISOString();
  const status = STATUS_VALUES.includes(r.status as SubmissionStatus)
    ? (r.status as SubmissionStatus)
    : "pending_submit";
  return {
    id,
    campaign_id: campaignId,
    clip_id: String(r.clip_id ?? ""),
    clip_title: typeof r.clip_title === "string" ? r.clip_title : undefined,
    platform: String(r.platform ?? ""),
    posted_url: String(r.post_url ?? r.posted_url ?? ""),
    status,
    posted_at: postedAt,
    deadline_at: deadline,
    views: r.views == null ? undefined : toNum(r.views),
    estimated_payout: r.estimated_payout == null ? undefined : toNum(r.estimated_payout),
  };
}

function normalizeCompliance(raw: unknown): ComplianceResult | null {
  if (!raw || typeof raw !== "object") return null;
  const r = raw as Record<string, unknown>;
  let checks: ComplianceCheck[] = [];
  if (Array.isArray(r.checks)) {
    checks = r.checks
      .map((c, i): ComplianceCheck | null => {
        if (!c || typeof c !== "object") return null;
        const rec = c as Record<string, unknown>;
        const key = String(rec.key ?? rec.id ?? rec.name ?? `check_${i}`);
        return {
          key,
          label: String(rec.label ?? rec.name ?? key),
          passed: Boolean(rec.passed ?? rec.ok ?? rec.pass),
          warn: !Boolean(rec.passed ?? rec.ok ?? rec.pass) && /^(warn|warning|info|advisory)$/i.test(String(rec.severity ?? "")) || Boolean(rec.warn),
          detail: rec.detail == null ? (rec.message == null ? undefined : String(rec.message)) : String(rec.detail),
        };
      })
      .filter((c): c is ComplianceCheck => c !== null);
  } else if (r.checks && typeof r.checks === "object") {
    checks = Object.entries(r.checks as Record<string, unknown>).map(([key, v]) => ({
      key,
      label: key.replace(/_/g, " "),
      passed: Boolean(v),
    }));
  }
  if (checks.length === 0) return null;
  const passed =
    typeof r.passed === "boolean"
      ? r.passed
      : typeof r.ok === "boolean"
        ? r.ok
        : checks.every((c) => c.passed || c.warn);
  return { passed, checks };
}

type ClipLike = Pick<Clip, "id" | "title" | "duration_ms" | "game_id" | "transcript" | "edited_clip_path" | "clip_path" | "format_recommendation">;

function localValidate(clip: ClipLike, campaign: WhopCampaign): ComplianceResult {
  const durS = clip.duration_ms != null ? clip.duration_ms / 1000 : null;
  const vertical =
    /vertical|9x16|9:16|shorts|tiktok/i.test(clip.format_recommendation ?? "") ||
    /vertical|9x16|1080x1920/i.test(clip.edited_clip_path ?? "");
  const hasCaptions = Boolean(clip.transcript && clip.transcript.trim());
  const checks: ComplianceCheck[] = [
    {
      key: "vertical_9_16",
      label: "9:16 vertical format",
      passed: vertical,
      detail: vertical ? "Vertical export detected" : "Export a 9:16 vertical version in the Editor",
    },
    {
      key: "duration",
      label: `Duration ${campaign.min_duration_s}–${campaign.max_duration_s}s`,
      passed: durS != null && durS >= campaign.min_duration_s && durS <= campaign.max_duration_s,
      detail: durS != null ? `Clip is ${durS.toFixed(1)}s` : "Duration unknown",
    },
    {
      key: "transformative",
      label: "Transformative captions / meme footprint",
      passed: hasCaptions,
      detail: hasCaptions
        ? "Captions present — transformative edit"
        : "Add captions or a meme overlay to qualify as transformative",
    },
    {
      key: "hashtags",
      label: `Required hashtags: ${campaign.required_hashtags.join(" ") || "none"}`,
      passed: true,
      warn: campaign.required_hashtags.length > 0,
      detail: "Verified at posting time — paste these into your caption",
    },
  ];
  return { passed: checks.every((c) => c.passed || c.warn), checks };
}

/* ───────────────────── Helpers ───────────────────── */

const INPUT_CLS = "w-full text-sm bg-muted border border-border rounded px-3 py-1.5";
const BENTO_CARD = "bg-card/90 border-border/70 shadow-sm";

function formatMoney(n: number): string {
  return `$${n.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

function formatViews(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(n % 1_000_000 === 0 ? 0 : 1)}M`;
  if (n >= 1_000) return `${Math.round(n / 1_000)}K`;
  return String(n);
}

function formatCountdown(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000));
  const m = Math.floor(total / 60);
  const s = total % 60;
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

function toDraft(c?: WhopCampaign): CampaignDraft {
  return {
    id: c?.id ?? "",
    brand_name: c?.brand_name ?? "",
    campaign_name: c?.campaign_name ?? "",
    cpm_rate: String(c?.cpm_rate ?? 2),
    budget_remaining: String(c?.budget_remaining ?? 1000),
    max_payout_per_clip: String(c?.max_payout_per_clip ?? 100),
    platforms: (c?.platforms ?? ["tiktok", "youtube_shorts"]).join(", "),
    required_hashtags: (c?.required_hashtags ?? []).join(" "),
    submission_window_min: String(c?.submission_window_min ?? 30),
    min_duration_s: String(c?.min_duration_s ?? 15),
    max_duration_s: String(c?.max_duration_s ?? 60),
  };
}

function fromDraft(d: CampaignDraft): Omit<WhopCampaign, "id"> & { id: string | null } {
  return {
    id: d.id || null,
    brand_name: d.brand_name.trim(),
    campaign_name: d.campaign_name.trim(),
    cpm_rate: toNum(d.cpm_rate),
    budget_remaining: toNum(d.budget_remaining),
    max_payout_per_clip: toNum(d.max_payout_per_clip),
    platforms: toStrList(d.platforms),
    required_hashtags: toStrList(d.required_hashtags).map((h) => (h.startsWith("#") ? h : `#${h}`)),
    submission_window_min: Math.max(1, toNum(d.submission_window_min, 30)),
    min_duration_s: toNum(d.min_duration_s, 15),
    max_duration_s: toNum(d.max_duration_s, 60),
  };
}

const STATUS_STYLE: Record<SubmissionStatus, string> = {
  pending_submit: "bg-amber-500/15 text-amber-300 border-amber-500/40",
  submitted: "bg-sky-500/15 text-sky-300 border-sky-500/40",
  verified: "bg-violet-500/15 text-violet-300 border-violet-500/40",
  approved: "bg-teal-500/15 text-teal-300 border-teal-500/40",
  rejected: "bg-rose-500/15 text-rose-300 border-rose-500/40",
  paid: "bg-emerald-500/15 text-emerald-300 border-emerald-500/40",
};

const NEXT_STATUS: Partial<Record<SubmissionStatus, SubmissionStatus>> = {
  pending_submit: "submitted",
  submitted: "verified",
  verified: "paid",
  approved: "paid",
};

const NEXT_LABEL: Partial<Record<SubmissionStatus, string>> = {
  pending_submit: "Mark Submitted",
  submitted: "Mark Verified",
  verified: "Mark Paid",
  approved: "Mark Paid",
};

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="block space-y-1">
      <span className="text-[11px] font-medium uppercase tracking-wider text-muted-foreground">{label}</span>
      {children}
    </label>
  );
}

/* ───────────────────── View ───────────────────── */

export function WhopHub() {
  const [backendLive, setBackendLive] = useState(false);
  const [loading, setLoading] = useState(true);
  const [campaigns, setCampaigns] = useState<WhopCampaign[]>([]);
  const [submissions, setSubmissions] = useState<WhopSubmission[]>([]);
  const [clips, setClips] = useState<ClipLike[]>([]);

  const [apiKey, setApiKey] = useState("");
  const [companyId, setCompanyId] = useState("");
  const [connBusy, setConnBusy] = useState<"save" | "test" | "sync" | null>(null);
  const [connMessage, setConnMessage] = useState<{ ok: boolean; text: string } | null>(null);

  const [draft, setDraft] = useState<CampaignDraft | null>(null);
  const [selectedCampaignId, setSelectedCampaignId] = useState<string>("");
  const [views, setViews] = useState(250_000);

  const [selectedClipId, setSelectedClipId] = useState<string>("");
  const [compliance, setCompliance] = useState<ComplianceResult | null>(null);
  const [validating, setValidating] = useState(false);
  const [postedUrl, setPostedUrl] = useState("");
  const [platform, setPlatform] = useState("");
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    const t = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(t);
  }, []);

  /* ── Loading ── */

  const loadAll = useCallback(async () => {
    setLoading(true);
    let live = false;
    let camps: WhopCampaign[] = [];
    try {
      const rawCamps = await call<unknown[]>("list_whop_campaigns");
      camps = (Array.isArray(rawCamps) ? rawCamps : [])
        .map(normalizeCampaign)
        .filter((c): c is WhopCampaign => c !== null);
      live = true;
    } catch {
      camps = lsRead<WhopCampaign[]>(LS_CAMPAIGNS, []);
    }

    const alreadySeeded = lsRead<boolean>(LS_SEEDED, false);
    if (camps.length === 0 && !alreadySeeded) {
      lsWrite(LS_SEEDED, true);
      if (live) {
        for (const seed of SEED_CAMPAIGNS) {
          try {
            await call("upsert_whop_campaign", { campaign: { ...seed, id: null } });
          } catch {
            /* seed best-effort */
          }
        }
        try {
          const rawCamps = await call<unknown[]>("list_whop_campaigns");
          camps = (Array.isArray(rawCamps) ? rawCamps : [])
            .map(normalizeCampaign)
            .filter((c): c is WhopCampaign => c !== null);
        } catch {
          /* keep empty */
        }
      } else {
        camps = SEED_CAMPAIGNS.map((c) => ({ ...c, id: newId("camp") }));
        lsWrite(LS_CAMPAIGNS, camps);
      }
    }
    setCampaigns(camps);
    setBackendLive(live);
    setSelectedCampaignId((prev) => (prev && camps.some((c) => c.id === prev) ? prev : camps[0]?.id ?? ""));

    let subs: WhopSubmission[] = [];
    try {
      if (live) {
        const rawSubs = await call<unknown[]>("list_whop_submissions", { campaignId: null });
        subs = (Array.isArray(rawSubs) ? rawSubs : [])
          .map((s) => normalizeSubmission(s, camps))
          .filter((s): s is WhopSubmission => s !== null);
      } else {
        subs = lsRead<unknown[]>(LS_SUBMISSIONS, [])
          .map((s) => normalizeSubmission(s, camps))
          .filter((s): s is WhopSubmission => s !== null);
      }
    } catch {
      subs = [];
    }
    setSubmissions(subs);

    try {
      const rawClips = await call<Clip[]>("list_clips", { gameId: null, status: null, limit: 200 });
      const usable = (Array.isArray(rawClips) ? rawClips : []).filter(
        (c) => c.status === "approved" || c.status === "processed",
      );
      setClips(usable);
    } catch {
      setClips(DEMO_CLIPS);
    }

    if (live) {
      try {
        const cfg = await call<Record<string, unknown>>("get_ai_provider_settings");
        if (typeof cfg.whop_api_key === "string") setApiKey(cfg.whop_api_key);
        if (typeof cfg.whop_company_id === "string") setCompanyId(cfg.whop_company_id);
      } catch {
        /* optional */
      }
    } else {
      setApiKey(lsRead<string>("gp_whop_api_key", ""));
      setCompanyId(lsRead<string>("gp_whop_company_id", ""));
    }
    setLoading(false);
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  /* ── Connection bar ── */

  const saveConnection = async () => {
    setConnBusy("save");
    try {
      if (backendLive) {
        await call("save_ai_provider_settings", {
          settings: { whop_api_key: apiKey.trim(), whop_company_id: companyId.trim() },
        });
      } else {
        lsWrite("gp_whop_api_key", apiKey.trim());
        lsWrite("gp_whop_company_id", companyId.trim());
      }
      toast.success("Whop credentials saved");
    } catch (e) {
      toast.error(`Save failed: ${e}`);
    } finally {
      setConnBusy(null);
    }
  };

  const describeResult = (res: unknown, fallback: string): string => {
    if (typeof res === "string") return res;
    if (res && typeof res === "object") {
      const r = res as Record<string, unknown>;
      if (typeof r.message === "string") return r.message;
      if (typeof r.detail === "string") return r.detail;
    }
    return fallback;
  };

  const testConnection = async () => {
    setConnBusy("test");
    setConnMessage(null);
    try {
      const res = await call<unknown>("test_whop_connection", {
        apiKey: apiKey.trim() || null,
        companyId: companyId.trim() || null,
      });
      const ok = !(res && typeof res === "object" && (res as Record<string, unknown>).ok === false);
      const text = describeResult(res, "Connected to Whop");
      setConnMessage({ ok, text });
      if (ok) toast.success(text);
      else toast.error(text);
    } catch (e) {
      setConnMessage({ ok: false, text: String(e) });
      toast.error(`Whop connection failed: ${e}`);
    } finally {
      setConnBusy(null);
    }
  };

  const syncExports = async () => {
    setConnBusy("sync");
    setConnMessage(null);
    try {
      const res = await call<unknown>("sync_whop_exports", { resources: null });
      let text = describeResult(res, "Whop exports synced");
      let syncOk = true;
      if (res && typeof res === "object" && Array.isArray((res as Record<string, unknown>).results)) {
        const results = (res as { results: Array<{ ok?: boolean }> }).results;
        const okCount = results.filter((r) => r.ok).length;
        text = `Synced ${okCount}/${results.length} Whop resources`;
        syncOk = okCount === results.length;
      }
      setConnMessage({ ok: syncOk, text });
      if (syncOk) toast.success(text);
      else toast.warning(text);
      await loadAll();
    } catch (e) {
      setConnMessage({ ok: false, text: String(e) });
      toast.error(`Sync failed: ${e}`);
    } finally {
      setConnBusy(null);
    }
  };

  /* ── Campaign CRUD ── */

  const saveCampaign = async () => {
    if (!draft) return;
    const payload = fromDraft(draft);
    if (!payload.brand_name || !payload.campaign_name) {
      toast.error("Brand and campaign name are required");
      return;
    }
    try {
      if (backendLive) {
        await call("upsert_whop_campaign", { campaign: payload });
      } else {
        const id = payload.id ?? newId("camp");
        const next: WhopCampaign = { ...payload, id };
        const merged = campaigns.some((c) => c.id === id)
          ? campaigns.map((c) => (c.id === id ? next : c))
          : [...campaigns, next];
        lsWrite(LS_CAMPAIGNS, merged);
      }
      toast.success("Campaign saved");
      setDraft(null);
      await loadAll();
    } catch (e) {
      toast.error(`Could not save campaign: ${e}`);
    }
  };

  const deleteCampaign = async (id: string) => {
    try {
      if (backendLive) {
        await call("delete_whop_campaign", { id });
      } else {
        lsWrite(LS_CAMPAIGNS, campaigns.filter((c) => c.id !== id));
      }
      toast.success("Campaign deleted");
      await loadAll();
    } catch (e) {
      toast.error(`Could not delete campaign: ${e}`);
    }
  };

  /* ── Estimator ── */

  const selectedCampaign = useMemo(
    () => campaigns.find((c) => c.id === selectedCampaignId) ?? null,
    [campaigns, selectedCampaignId],
  );

  const estimate = useMemo(() => {
    if (!selectedCampaign) return null;
    const gross = (views / 1000) * selectedCampaign.cpm_rate;
    const capped = Math.min(gross, selectedCampaign.max_payout_per_clip);
    const payout = Math.min(capped, selectedCampaign.budget_remaining);
    const cap: "none" | "clip" | "budget" =
      payout < capped ? "budget" : gross > selectedCampaign.max_payout_per_clip ? "clip" : "none";
    const capViews =
      selectedCampaign.cpm_rate > 0
        ? Math.ceil((selectedCampaign.max_payout_per_clip / selectedCampaign.cpm_rate) * 1000)
        : 0;
    return { gross, payout, cap, capViews };
  }, [selectedCampaign, views]);

  /* ── Compliance + submissions ── */

  const selectedClip = clips.find((c) => c.id === selectedClipId) ?? null;

  useEffect(() => {
    if (!selectedCampaign) return;
    setPlatform((prev) => (prev && selectedCampaign.platforms.includes(prev) ? prev : selectedCampaign.platforms[0] ?? ""));
  }, [selectedCampaign]);

  const runValidation = async () => {
    if (!selectedClip || !selectedCampaign) {
      toast.error("Select a campaign and an approved clip first");
      return;
    }
    setValidating(true);
    setCompliance(null);
    try {
      const raw = await call<unknown>("validate_clip_for_whop", {
        clipId: selectedClip.id,
        campaignId: selectedCampaign.id,
        clipDurationS: selectedClip.duration_ms != null ? selectedClip.duration_ms / 1000 : null,
        hasCaptions: Boolean(selectedClip.transcript && selectedClip.transcript.trim()),
        captionText: selectedClip.title ?? null,
      });
      setCompliance(normalizeCompliance(raw) ?? localValidate(selectedClip, selectedCampaign));
    } catch {
      setCompliance(localValidate(selectedClip, selectedCampaign));
    } finally {
      setValidating(false);
    }
  };

  const logSubmission = async () => {
    if (!selectedClip || !selectedCampaign) return;
    if (!postedUrl.trim()) {
      toast.error("Paste the posted URL first");
      return;
    }
    const postedAt = new Date();
    const deadline = new Date(postedAt.getTime() + selectedCampaign.submission_window_min * 60_000);
    const payload = {
      campaign_id: selectedCampaign.id,
      clip_id: selectedClip.id,
      platform,
      post_url: postedUrl.trim(),
      posted_at: postedAt.toISOString(),
    };
    try {
      if (backendLive) {
        await call("create_whop_submission", { submission: payload });
      } else {
        const next = [
          ...submissions,
          {
            ...payload,
            id: newId("sub"),
            posted_url: payload.post_url,
            clip_title: selectedClip.title ?? "Untitled clip",
            status: "pending_submit" as SubmissionStatus,
            deadline_at: deadline.toISOString(),
          },
        ];
        lsWrite(LS_SUBMISSIONS, next);
      }
      toast.success(`Submission logged — ${selectedCampaign.submission_window_min}m window started`);
      setPostedUrl("");
      await loadAll();
    } catch (e) {
      toast.error(`Could not log submission: ${e}`);
    }
  };

  const advanceSubmission = async (sub: WhopSubmission) => {
    const next = NEXT_STATUS[sub.status];
    if (!next) return;
    try {
      if (backendLive) {
        await call("update_whop_submission", { id: sub.id, status: next });
      } else {
        lsWrite(
          LS_SUBMISSIONS,
          submissions.map((s) => (s.id === sub.id ? { ...s, status: next } : s)),
        );
      }
      await loadAll();
    } catch (e) {
      toast.error(`Could not update submission: ${e}`);
    }
  };

  const removeSubmission = async (id: string) => {
    try {
      if (backendLive) {
        await call("delete_whop_submission", { id });
      } else {
        lsWrite(LS_SUBMISSIONS, submissions.filter((s) => s.id !== id));
      }
      await loadAll();
    } catch (e) {
      toast.error(`Could not delete submission: ${e}`);
    }
  };

  const setDraftField = (key: keyof CampaignDraft, value: string) =>
    setDraft((d) => (d ? { ...d, [key]: value } : d));

  const totals = useMemo(() => {
    const open = submissions.filter((s) => s.status === "pending_submit").length;
    const paid = submissions.filter((s) => s.status === "paid").length;
    const budget = campaigns.reduce((sum, c) => sum + c.budget_remaining, 0);
    return { open, paid, budget };
  }, [submissions, campaigns]);

  /* ── Render ── */

  return (
    <div data-testid="whop-hub-view" className="space-y-6 pb-8">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight flex items-center gap-2">
            <Trophy className="h-6 w-6 text-amber-400" />
            Whop Content Rewards Hub
          </h1>
          <p className="text-sm text-muted-foreground mt-0.5">
            Pick a clipping campaign, validate your clip against its rules, and submit inside the payout window.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Badge
            data-testid="whop-backend-badge"
            variant="outline"
            className={backendLive ? "border-emerald-500/40 text-emerald-300" : "border-amber-500/40 text-amber-300"}
          >
            {backendLive ? "Live backend" : "Local preview"}
          </Badge>
          <Button size="icon" variant="ghost" onClick={() => void loadAll()} disabled={loading} title="Refresh Whop Hub">
            <RefreshCw className={`h-4 w-4 ${loading ? "animate-spin" : ""}`} />
          </Button>
        </div>
      </div>

      {/* Stat strip */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        {[
          { label: "Active Campaigns", value: String(campaigns.length), tone: "text-foreground" },
          { label: "Open Windows", value: String(totals.open), tone: "text-amber-300" },
          { label: "Paid Submissions", value: String(totals.paid), tone: "text-emerald-300" },
          { label: "Total Budget Left", value: formatMoney(totals.budget), tone: "text-sky-300" },
        ].map((s) => (
          <div key={s.label} className="rounded-lg border border-border/60 bg-card/90 p-3">
            <p className="text-[11px] text-muted-foreground">{s.label}</p>
            <p className={`mt-1 text-xl font-bold tabular-nums ${s.tone}`}>{s.value}</p>
          </div>
        ))}
      </div>

      {/* Connection bar */}
      <Card data-testid="whop-connection-bar" className={BENTO_CARD}>
        <CardHeader className="pb-3">
          <CardTitle className="text-sm flex items-center gap-2">
            <Plug className="h-4 w-4 text-primary" />
            Whop API Connection
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-3">
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <Field label="Whop API Key">
              <input
                type="password"
                aria-label="Whop API Key"
                data-testid="whop-api-key-input"
                className={INPUT_CLS}
                placeholder="whop_xxxxxxxxxxxxxxxx"
                value={apiKey}
                onChange={(e) => setApiKey(e.target.value)}
              />
            </Field>
            <Field label="Company / Account ID">
              <input
                type="text"
                aria-label="Whop Company ID"
                data-testid="whop-company-id-input"
                className={INPUT_CLS}
                placeholder="biz_xxxxxxxxxxxx"
                value={companyId}
                onChange={(e) => setCompanyId(e.target.value)}
              />
            </Field>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Button size="sm" variant="outline" onClick={saveConnection} disabled={connBusy !== null}>
              {connBusy === "save" ? "Saving..." : "Save Credentials"}
            </Button>
            <Button size="sm" data-testid="whop-test-connection" onClick={testConnection} disabled={connBusy !== null} className="gap-1.5">
              <ShieldCheck className="h-3.5 w-3.5" />
              {connBusy === "test" ? "Testing..." : "Test Connection"}
            </Button>
            <Button size="sm" variant="outline" data-testid="whop-sync-exports" onClick={syncExports} disabled={connBusy !== null} className="gap-1.5">
              <RefreshCw className={`h-3.5 w-3.5 ${connBusy === "sync" ? "animate-spin" : ""}`} />
              {connBusy === "sync" ? "Syncing..." : "Sync Whop Exports"}
            </Button>
            {connMessage && (
              <span className={`text-xs ${connMessage.ok ? "text-emerald-300" : "text-rose-300"}`}>{connMessage.text}</span>
            )}
          </div>
        </CardContent>
      </Card>

      {/* Campaigns grid */}
      <section data-testid="whop-campaigns" className="space-y-3">
        <div className="flex items-center justify-between">
          <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">Active Clipping Campaigns</p>
          <Button size="sm" variant="outline" className="gap-1.5" onClick={() => setDraft(toDraft())}>
            <Plus className="h-3.5 w-3.5" />
            Add Campaign
          </Button>
        </div>

        {draft && (
          <Card data-testid="whop-campaign-form" className={`${BENTO_CARD} border-primary/40`}>
            <CardHeader className="pb-3">
              <CardTitle className="text-sm">{draft.id ? "Edit Campaign" : "New Campaign"}</CardTitle>
            </CardHeader>
            <CardContent className="space-y-3">
              <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                <Field label="Brand">
                  <input className={INPUT_CLS} value={draft.brand_name} onChange={(e) => setDraftField("brand_name", e.target.value)} />
                </Field>
                <Field label="Campaign">
                  <input className={INPUT_CLS} value={draft.campaign_name} onChange={(e) => setDraftField("campaign_name", e.target.value)} />
                </Field>
                <Field label="Platforms (comma separated)">
                  <input className={INPUT_CLS} value={draft.platforms} onChange={(e) => setDraftField("platforms", e.target.value)} />
                </Field>
                <Field label="CPM Rate ($ / 1K views)">
                  <input type="number" step="0.1" min="0" className={INPUT_CLS} value={draft.cpm_rate} onChange={(e) => setDraftField("cpm_rate", e.target.value)} />
                </Field>
                <Field label="Budget Remaining ($)">
                  <input type="number" min="0" className={INPUT_CLS} value={draft.budget_remaining} onChange={(e) => setDraftField("budget_remaining", e.target.value)} />
                </Field>
                <Field label="Max Payout / Clip ($)">
                  <input type="number" min="0" className={INPUT_CLS} value={draft.max_payout_per_clip} onChange={(e) => setDraftField("max_payout_per_clip", e.target.value)} />
                </Field>
                <Field label="Required Hashtags">
                  <input className={INPUT_CLS} placeholder="#ad #brand" value={draft.required_hashtags} onChange={(e) => setDraftField("required_hashtags", e.target.value)} />
                </Field>
                <Field label="Submission Window (min)">
                  <input type="number" min="1" className={INPUT_CLS} value={draft.submission_window_min} onChange={(e) => setDraftField("submission_window_min", e.target.value)} />
                </Field>
                <div className="grid grid-cols-2 gap-3">
                  <Field label="Min Duration (s)">
                    <input type="number" min="1" className={INPUT_CLS} value={draft.min_duration_s} onChange={(e) => setDraftField("min_duration_s", e.target.value)} />
                  </Field>
                  <Field label="Max Duration (s)">
                    <input type="number" min="1" className={INPUT_CLS} value={draft.max_duration_s} onChange={(e) => setDraftField("max_duration_s", e.target.value)} />
                  </Field>
                </div>
              </div>
              <div className="flex gap-2 justify-end">
                <Button size="sm" variant="ghost" onClick={() => setDraft(null)}>Cancel</Button>
                <Button size="sm" onClick={saveCampaign}>Save Campaign</Button>
              </div>
            </CardContent>
          </Card>
        )}

        {campaigns.length === 0 && !loading && (
          <p className="text-sm text-muted-foreground">No campaigns yet — add one to start estimating payouts.</p>
        )}

        <div className="grid grid-cols-1 lg:grid-cols-2 xl:grid-cols-3 gap-4">
          {campaigns.map((c) => {
            const active = c.id === selectedCampaignId;
            return (
              <Card
                key={c.id}
                data-testid="whop-campaign-card"
                className={`${BENTO_CARD} cursor-pointer transition-colors ${active ? "border-primary/60 ring-1 ring-primary/30" : "hover:border-border"}`}
                onClick={() => setSelectedCampaignId(c.id)}
              >
                <CardHeader className="pb-2 flex flex-row items-start justify-between space-y-0">
                  <div className="min-w-0">
                    <p className="text-[11px] uppercase tracking-wider text-muted-foreground truncate">{c.brand_name}</p>
                    <CardTitle className="text-sm truncate">{c.campaign_name}</CardTitle>
                  </div>
                  <Badge variant="outline" className="shrink-0 gap-1 border-amber-500/40 text-amber-300">
                    <Timer className="h-3 w-3" />
                    {c.submission_window_min}m
                  </Badge>
                </CardHeader>
                <CardContent className="space-y-3">
                  <div className="grid grid-cols-3 gap-2 text-center">
                    <div className="rounded-md border border-border/60 bg-background/60 p-2">
                      <p className="text-[10px] text-muted-foreground">CPM</p>
                      <p className="text-sm font-bold tabular-nums text-emerald-300">{formatMoney(c.cpm_rate)}</p>
                    </div>
                    <div className="rounded-md border border-border/60 bg-background/60 p-2">
                      <p className="text-[10px] text-muted-foreground">Max / clip</p>
                      <p className="text-sm font-bold tabular-nums">{formatMoney(c.max_payout_per_clip)}</p>
                    </div>
                    <div className="rounded-md border border-border/60 bg-background/60 p-2">
                      <p className="text-[10px] text-muted-foreground">Budget</p>
                      <p className="text-sm font-bold tabular-nums text-sky-300">{formatMoney(c.budget_remaining)}</p>
                    </div>
                  </div>
                  <div className="flex flex-wrap gap-1">
                    {c.platforms.map((p) => (
                      <Badge key={p} variant="secondary" className="text-[10px]">{p.replace(/_/g, " ")}</Badge>
                    ))}
                    <Badge variant="outline" className="text-[10px]">{c.min_duration_s}–{c.max_duration_s}s</Badge>
                  </div>
                  <p className="text-xs text-muted-foreground truncate">{c.required_hashtags.join(" ") || "No required hashtags"}</p>
                  <div className="flex justify-end gap-1" onClick={(e) => e.stopPropagation()}>
                    <Button size="icon" variant="ghost" title="Edit campaign" onClick={() => setDraft(toDraft(c))}>
                      <Pencil className="h-3.5 w-3.5" />
                    </Button>
                    <Button size="icon" variant="ghost" title="Delete campaign" onClick={() => void deleteCampaign(c.id)}>
                      <Trash2 className="h-3.5 w-3.5 text-rose-400" />
                    </Button>
                  </div>
                </CardContent>
              </Card>
            );
          })}
        </div>
      </section>

      <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
        {/* Estimator */}
        <Card data-testid="whop-payout-estimator" className={BENTO_CARD}>
          <CardHeader className="pb-3">
            <CardTitle className="text-sm flex items-center gap-2">
              <DollarSign className="h-4 w-4 text-emerald-400" />
              Live CPM &amp; Payout Estimator
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-4">
            {!selectedCampaign || !estimate ? (
              <p className="text-sm text-muted-foreground">Select a campaign above to estimate payouts.</p>
            ) : (
              <>
                <p className="text-xs text-muted-foreground">
                  {selectedCampaign.brand_name} · {selectedCampaign.campaign_name} · {formatMoney(selectedCampaign.cpm_rate)} CPM
                </p>
                <div className="space-y-2">
                  <div className="flex items-baseline justify-between">
                    <span className="text-[11px] uppercase tracking-wider text-muted-foreground">Expected Views</span>
                    <span data-testid="whop-views-value" className="text-lg font-bold tabular-nums">{formatViews(views)}</span>
                  </div>
                  <input
                    type="range"
                    aria-label="Expected views"
                    data-testid="whop-views-slider"
                    className="w-full accent-primary"
                    min={10_000}
                    max={1_000_000}
                    step={10_000}
                    value={views}
                    onChange={(e) => setViews(Number(e.target.value))}
                  />
                  <div className="flex justify-between text-[10px] text-muted-foreground">
                    <span>10K</span>
                    <span>500K</span>
                    <span>1M</span>
                  </div>
                </div>
                <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/5 p-4 text-center">
                  <p className="text-[11px] uppercase tracking-wider text-muted-foreground">Estimated Payout</p>
                  <p data-testid="whop-estimated-payout" className="mt-1 text-3xl font-bold tabular-nums text-emerald-300">
                    {formatMoney(estimate.payout)}
                  </p>
                  <p className="mt-1 text-xs text-muted-foreground tabular-nums">
                    {formatViews(views)} ÷ 1K × {formatMoney(selectedCampaign.cpm_rate)} = {formatMoney(estimate.gross)} uncapped
                  </p>
                  {estimate.cap !== "none" && (
                    <Badge variant="outline" className="mt-2 border-amber-500/40 text-amber-300">
                      {estimate.cap === "clip"
                        ? `Capped at ${formatMoney(selectedCampaign.max_payout_per_clip)} max/clip`
                        : `Limited by ${formatMoney(selectedCampaign.budget_remaining)} remaining budget`}
                    </Badge>
                  )}
                </div>
                {estimate.capViews > 0 && (
                  <p className="text-xs text-muted-foreground">
                    Max payout reached at {formatViews(estimate.capViews)} views — extra views earn nothing.
                  </p>
                )}
              </>
            )}
          </CardContent>
        </Card>

        {/* Compliance */}
        <Card data-testid="whop-compliance" className={BENTO_CARD}>
          <CardHeader className="pb-3">
            <CardTitle className="text-sm flex items-center gap-2">
              <ShieldCheck className="h-4 w-4 text-sky-400" />
              Clip Compliance &amp; Submission
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              <Field label="Campaign">
                <select
                  aria-label="Campaign"
                  className={INPUT_CLS}
                  value={selectedCampaignId}
                  onChange={(e) => {
                    setSelectedCampaignId(e.target.value);
                    setCompliance(null);
                  }}
                >
                  {campaigns.map((c) => (
                    <option key={c.id} value={c.id}>{c.brand_name} — {c.campaign_name}</option>
                  ))}
                </select>
              </Field>
              <Field label="Approved Clip">
                <select
                  aria-label="Approved clip"
                  data-testid="whop-clip-select"
                  className={INPUT_CLS}
                  value={selectedClipId}
                  onChange={(e) => {
                    setSelectedClipId(e.target.value);
                    setCompliance(null);
                  }}
                >
                  <option value="">Select a clip…</option>
                  {clips.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.title ?? "Untitled clip"}
                      {c.duration_ms != null ? ` (${Math.round(c.duration_ms / 1000)}s)` : ""}
                    </option>
                  ))}
                </select>
              </Field>
            </div>
            <Button
              size="sm"
              data-testid="whop-validate"
              onClick={runValidation}
              disabled={validating || !selectedClip || !selectedCampaign}
              className="gap-1.5"
            >
              <ShieldCheck className="h-3.5 w-3.5" />
              {validating ? "Validating..." : "Run Compliance Check"}
            </Button>

            {compliance && (
              <div data-testid="whop-checklist" className="space-y-1.5">
                <div className="flex items-center gap-2">
                  <Badge className={compliance.passed ? "bg-emerald-500/20 text-emerald-300" : "bg-rose-500/20 text-rose-300"}>
                    {compliance.passed ? "Eligible" : "Not eligible"}
                  </Badge>
                </div>
                {compliance.checks.map((c) => (
                  <div key={c.key} className="flex items-start gap-2 rounded-md border border-border/60 bg-background/60 px-3 py-2">
                    {c.passed && !c.warn ? (
                      <CheckCircle2 className="h-4 w-4 mt-0.5 shrink-0 text-emerald-400" />
                    ) : c.warn ? (
                      <AlertTriangle className="h-4 w-4 mt-0.5 shrink-0 text-amber-400" />
                    ) : (
                      <XCircle className="h-4 w-4 mt-0.5 shrink-0 text-rose-400" />
                    )}
                    <div className="min-w-0">
                      <p className="text-sm">{c.label}</p>
                      {c.detail && <p className="text-xs text-muted-foreground">{c.detail}</p>}
                    </div>
                  </div>
                ))}
              </div>
            )}

            {compliance && selectedCampaign && (
              <div className="space-y-2 border-t border-border/60 pt-3">
                <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                  Log Posted URL — starts {selectedCampaign.submission_window_min}m window
                </p>
                <div className="flex flex-wrap gap-2">
                  <select
                    aria-label="Posted platform"
                    className="text-sm bg-muted border border-border rounded px-2 py-1.5"
                    value={platform}
                    onChange={(e) => setPlatform(e.target.value)}
                  >
                    {selectedCampaign.platforms.map((p) => (
                      <option key={p} value={p}>{p.replace(/_/g, " ")}</option>
                    ))}
                  </select>
                  <input
                    type="url"
                    aria-label="Posted URL"
                    data-testid="whop-posted-url"
                    className="flex-1 min-w-[200px] text-sm bg-muted border border-border rounded px-3 py-1.5"
                    placeholder="https://www.tiktok.com/@you/video/..."
                    value={postedUrl}
                    onChange={(e) => setPostedUrl(e.target.value)}
                  />
                  <Button size="sm" data-testid="whop-log-submission" onClick={logSubmission} className="gap-1.5">
                    <Link2 className="h-3.5 w-3.5" />
                    Log Submission
                  </Button>
                </div>
              </div>
            )}
          </CardContent>
        </Card>
      </div>

      {/* Submission tracker */}
      <Card data-testid="whop-submission-tracker" className={BENTO_CARD}>
        <CardHeader className="pb-3">
          <CardTitle className="text-sm flex items-center gap-2">
            <Timer className="h-4 w-4 text-amber-400" />
            Submission Tracker
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-2">
          {submissions.length === 0 && (
            <p className="text-sm text-muted-foreground">
              No submissions yet. Validate a clip, post it, then log the URL to start its submission countdown.
            </p>
          )}
          {submissions.map((s) => {
            const camp = campaigns.find((c) => c.id === s.campaign_id);
            const remaining = new Date(s.deadline_at).getTime() - now;
            const open = s.status === "pending_submit";
            const expired = open && remaining <= 0;
            const urgent = open && remaining > 0 && remaining < 5 * 60_000;
            return (
              <div key={s.id} data-testid="whop-submission-row" className="flex flex-wrap items-center gap-3 rounded-lg border border-border/60 bg-background/60 px-3 py-2.5">
                <div className="min-w-0 flex-1">
                  <p className="text-sm font-medium truncate">{s.clip_title ?? clips.find((c) => c.id === s.clip_id)?.title ?? s.clip_id}</p>
                  <p className="text-xs text-muted-foreground truncate">
                    {camp ? `${camp.brand_name} · ${camp.campaign_name}` : s.campaign_id} · {s.platform.replace(/_/g, " ")} ·{" "}
                    <a className="underline" href={s.posted_url} target="_blank" rel="noreferrer">{s.posted_url}</a>
                  </p>
                </div>
                {open && (
                  <Badge
                    data-testid="whop-deadline-badge"
                    variant="outline"
                    className={`gap-1 tabular-nums ${expired ? "border-rose-500/50 text-rose-300" : urgent ? "border-rose-500/50 text-rose-300 animate-pulse" : "border-amber-500/40 text-amber-300"}`}
                  >
                    <Timer className="h-3 w-3" />
                    {expired ? "EXPIRED" : `${formatCountdown(remaining)} left`}
                  </Badge>
                )}
                <Badge variant="outline" className={STATUS_STYLE[s.status]}>{s.status}</Badge>
                {NEXT_STATUS[s.status] && (
                  <Button size="sm" variant="outline" onClick={() => void advanceSubmission(s)}>
                    {NEXT_LABEL[s.status]}
                  </Button>
                )}
                <Button size="icon" variant="ghost" title="Remove submission" onClick={() => void removeSubmission(s.id)}>
                  <Trash2 className="h-3.5 w-3.5 text-rose-400" />
                </Button>
              </div>
            );
          })}
        </CardContent>
      </Card>
    </div>
  );
}
