import { useState, useEffect, useCallback } from "react";
import { invoke } from "@tauri-apps/api/core";
import { open } from "@tauri-apps/plugin-dialog";
import { useNavigate } from "react-router-dom";
import {
  ArrowRight,
  Brain,
  Clapperboard,
  Film,
  Laugh,
  Mic,
  Plus,
  RefreshCw,
  Send,
  Sparkles,
  Trophy,
} from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import type { ClipStatusCounts, VoiceEnrollmentStatus } from "@/types";

interface PendingGameEntry {
  game_id: string;
  game_name?: string;
  count: number;
}

interface TrendPoint {
  index?: number;
  label?: string;
  approval_rate?: number;
  approval_pct?: number;
  agreement_rate?: number;
  agreement_pct?: number;
}

interface AiDashboardResponse {
  agreement_pct?: number;
  agreement_rate?: number;
  approval_pct?: number;
  approval_rate?: number;
  total_graded?: number;
  total_feedback?: number;
  approved_count?: number;
  rejected_count?: number;
  agreed_count?: number;
  disagreed_count?: number;
  trend_points?: TrendPoint[];
  trend?: TrendPoint[];
  trends?: TrendPoint[];
  rolling_trend?: TrendPoint[];
  stats?: {
    total_approved?: number;
    total_rejected?: number;
    total_agreed?: number;
    total_disagreed?: number;
    agreement_pct?: number;
    approval_pct?: number;
  };
}

const BENTO_CARD = "bg-card/90 border-border/70 shadow-sm";

function formatGameLabel(gameId: string): string {
  const labels: Record<string, string> = {
    league: "League",
    tft: "TFT",
    valorant: "Valorant",
    cs2: "CS2",
    fortnite: "Fortnite",
    apex: "Apex",
    overwatch: "Overwatch",
    minecraft: "Minecraft",
    tarkov: "Tarkov",
    poe: "Path of Exile",
    runescape: "RuneScape",
    cod: "Call of Duty",
    pubg: "PUBG",
    "rocket-league": "Rocket League",
    roblox: "Roblox",
    destiny2: "Destiny 2",
    battlefield: "Battlefield",
    "arc-raiders": "ARC Raiders",
    "project-zomboid": "Project Zomboid",
  };
  return (
    labels[gameId.toLowerCase()] ??
    gameId
      .split(/[-_]+/)
      .map((w) => (w ? w.charAt(0).toUpperCase() + w.slice(1) : ""))
      .join(" ")
  );
}

function normalizePendingGames(raw: unknown): PendingGameEntry[] {
  if (Array.isArray(raw)) {
    return raw
      .map((item): PendingGameEntry | null => {
        if (!item || typeof item !== "object") return null;
        const rec = item as Record<string, unknown>;
        const gameId = String(rec.game_id ?? rec.game ?? "").trim();
        const count = Number(rec.count ?? rec.pending ?? rec.pending_review ?? 0);
        if (!gameId || !Number.isFinite(count) || count <= 0) return null;
        return {
          game_id: gameId,
          game_name: typeof rec.game_name === "string" ? rec.game_name : undefined,
          count,
        };
      })
      .filter((x): x is PendingGameEntry => x !== null)
      .sort((a, b) => b.count - a.count);
  }
  if (raw && typeof raw === "object") {
    return Object.entries(raw as Record<string, unknown>)
      .map(([game_id, val]) => ({
        game_id,
        count: Number(val ?? 0),
      }))
      .filter((x) => x.game_id && Number.isFinite(x.count) && x.count > 0)
      .sort((a, b) => b.count - a.count);
  }
  return [];
}

function toPct(val: number | undefined): number {
  if (typeof val !== "number" || !Number.isFinite(val)) return 0;
  return val <= 1 && val > 0 ? Math.round(val * 100) : Math.round(Math.max(0, Math.min(100, val)));
}

function buildSparklinePath(values: number[], width: number, height: number, pad = 6): string {
  if (values.length === 0) return "";
  if (values.length === 1) {
    const y = height - pad - ((values[0] / 100) * (height - pad * 2));
    return `M ${pad} ${y.toFixed(1)} L ${(width - pad).toFixed(1)} ${y.toFixed(1)}`;
  }
  const usableW = width - pad * 2;
  const usableH = height - pad * 2;
  return values
    .map((v, i) => {
      const x = pad + (i / (values.length - 1)) * usableW;
      const clamped = Math.max(0, Math.min(100, v));
      const y = height - pad - (clamped / 100) * usableH;
      return `${i === 0 ? "M" : "L"} ${x.toFixed(1)} ${y.toFixed(1)}`;
    })
    .join(" ");
}

function VoiceOrbEmblem({ enrolled }: { enrolled: boolean }) {
  return (
    <svg
      viewBox="0 0 88 88"
      className="h-16 w-16 shrink-0"
      aria-hidden="true"
    >
      <defs>
        <radialGradient id="gpCyanOrb" cx="50%" cy="50%" r="50%">
          <stop offset="0%" stopColor="#22d3ee" stopOpacity="0.95" />
          <stop offset="60%" stopColor="#0891b2" stopOpacity="0.45" />
          <stop offset="100%" stopColor="#0891b2" stopOpacity="0" />
        </radialGradient>
        <radialGradient id="gpAmberOrb" cx="50%" cy="50%" r="50%">
          <stop offset="0%" stopColor="#fbbf24" stopOpacity="0.9" />
          <stop offset="60%" stopColor="#d97706" stopOpacity="0.4" />
          <stop offset="100%" stopColor="#d97706" stopOpacity="0" />
        </radialGradient>
      </defs>
      <rect
        x="4"
        y="4"
        width="80"
        height="80"
        rx="20"
        fill="rgba(15, 23, 42, 0.85)"
        stroke={enrolled ? "rgba(34, 211, 238, 0.45)" : "rgba(148, 163, 184, 0.25)"}
        strokeWidth="1.5"
      />
      <circle cx="34" cy="40" r="22" fill="url(#gpCyanOrb)" opacity={enrolled ? 0.9 : 0.45} />
      <circle cx="56" cy="50" r="18" fill="url(#gpAmberOrb)" opacity={enrolled ? 0.85 : 0.4} />
      <circle cx="34" cy="40" r="6.5" fill="#22d3ee" />
      <circle cx="56" cy="50" r="5" fill="#fbbf24" />
      <path
        d="M 20 62 Q 34 52 44 58 T 68 54"
        fill="none"
        stroke="rgba(226, 232, 240, 0.65)"
        strokeWidth="1.75"
        strokeLinecap="round"
      />
    </svg>
  );
}

export function StudioOverview() {
  const navigate = useNavigate();
  const [loading, setLoading] = useState(true);
  const [queuingVideo, setQueuingVideo] = useState(false);
  const [aiProviderLabel, setAiProviderLabel] = useState("Local qwen3.5:9b");
  const [counts, setCounts] = useState<ClipStatusCounts>({
    total: 0,
    pending_review: 0,
    approved: 0,
    rejected: 0,
    posted: 0,
    processed: 0,
  });
  const [pendingByGame, setPendingByGame] = useState<PendingGameEntry[]>([]);
  const [aiDash, setAiDash] = useState<AiDashboardResponse | null>(null);
  const [voiceStatus, setVoiceStatus] = useState<VoiceEnrollmentStatus>({
    enrolled: false,
    sample_duration_s: null,
    updated_at: null,
    caption_color_mode: "simple",
    custom_glossary: "",
  });

  const loadOverview = useCallback(async () => {
    setLoading(true);
    try {
      const [statusRes, gameRes, dashRes, voiceRes] = await Promise.all([
        invoke<ClipStatusCounts>("get_clip_status_counts").catch(() => null),
        invoke<unknown>("get_pending_counts_by_game").catch(() => null),
        invoke<AiDashboardResponse>("get_ai_feedback_dashboard", { gameId: null }).catch(() => null),
        invoke<VoiceEnrollmentStatus>("get_voice_enrollment_status").catch(() => null),
      ]);

      if (statusRes) {
        setCounts({
          total: statusRes.total ?? 0,
          pending_review: statusRes.pending_review ?? 0,
          approved: statusRes.approved ?? 0,
          rejected: statusRes.rejected ?? 0,
          posted: statusRes.posted ?? 0,
          processed: statusRes.processed ?? 0,
        });
      }
      setPendingByGame(normalizePendingGames(gameRes));
      setAiDash(dashRes);
      if (voiceRes && typeof voiceRes.enrolled === "boolean") {
        setVoiceStatus(voiceRes);
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadOverview();
  }, [loadOverview]);

  useEffect(() => {
    let cancelled = false;
    invoke<Record<string, unknown>>("get_ai_provider_settings")
      .then((s) => {
        if (cancelled || !s) return;
        const mode = String(s.mode ?? s.ai_provider ?? "local");
        const local = typeof s.local_model === "string" && s.local_model ? s.local_model : "qwen3.5:9b";
        const gemini = typeof s.gemini_model === "string" && s.gemini_model ? s.gemini_model : "gemini-helium";
        if (mode === "gemini") setAiProviderLabel(`Gemini ${gemini.replace(/^gemini-/, "").replace(/(^|-)(\w)/g, (_m, _p, ch: string) => ` ${ch.toUpperCase()}`).trim()}`);
        else if (mode === "hybrid") setAiProviderLabel("Hybrid");
        else setAiProviderLabel(`Local ${local}`);
      })
      .catch(() => { /* default badge stays */ });
    return () => {
      cancelled = true;
    };
  }, []);

  const handleProcessVideo = async () => {
    if (queuingVideo) return;
    setQueuingVideo(true);
    try {
      const selected = await open({
        multiple: false,
        filters: [
          {
            name: "Video Files",
            extensions: ["mp4", "mkv", "mov", "webm", "avi", "flv", "ts"],
          },
        ],
      });
      if (typeof selected === "string" && selected.trim()) {
        await invoke("process_video_file", {
          videoPath: selected.trim(),
          gameId: null,
          skillId: "default-gaming",
        });
        toast.success("Video queued for highlight processing");
        navigate("/processing");
      }
    } catch (e) {
      toast.error(`Could not queue video: ${e}`);
      navigate("/processing");
    } finally {
      setQueuingVideo(false);
    }
  };

  const trendPoints: TrendPoint[] =
    aiDash?.trend_points ?? aiDash?.trend ?? aiDash?.trends ?? aiDash?.rolling_trend ?? [];
  const approvalSeries = trendPoints.map((p) => toPct(p.approval_pct ?? p.approval_rate));
  const agreementSeries = trendPoints.map((p) => toPct(p.agreement_pct ?? p.agreement_rate));

  const totalAgreed = aiDash?.agreed_count ?? aiDash?.stats?.total_agreed ?? 0;
  const totalDisagreed = aiDash?.disagreed_count ?? aiDash?.stats?.total_disagreed ?? 0;
  const derivedAgreementPct =
    aiDash?.agreement_pct ??
    aiDash?.stats?.agreement_pct ??
    (typeof aiDash?.agreement_rate === "number"
      ? toPct(aiDash.agreement_rate)
      : totalAgreed + totalDisagreed > 0
        ? Math.round((totalAgreed / (totalAgreed + totalDisagreed)) * 100)
        : 0);

  const totalApproved = aiDash?.approved_count ?? aiDash?.stats?.total_approved ?? 0;
  const totalRejected = aiDash?.rejected_count ?? aiDash?.stats?.total_rejected ?? 0;
  const totalGraded =
    aiDash?.total_graded ?? aiDash?.total_feedback ?? totalApproved + totalRejected;

  const approvalPath = buildSparklinePath(approvalSeries, 280, 68);
  const agreementPath = buildSparklinePath(agreementSeries, 280, 68);

  return (
    <div className="space-y-6 pb-8">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight flex flex-wrap items-center gap-2">
            Game Studio Overview
            <Badge
              data-testid="studio-ai-provider-badge"
              variant="outline"
              className="gap-1 border-primary/40 text-primary text-[11px] font-medium cursor-pointer"
              onClick={() => navigate("/settings")}
              title="Active AI Brain provider — click to change in Settings"
            >
              <Brain className="h-3 w-3" />
              {aiProviderLabel}
            </Badge>
          </h1>
          <p className="text-sm text-muted-foreground mt-0.5">
            Triage pending highlights, monitor AI taste calibration, and jump straight into editing or posting.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            size="sm"
            onClick={handleProcessVideo}
            disabled={queuingVideo}
            className="gap-1.5"
          >
            <Plus className="h-4 w-4" />
            {queuingVideo ? "Queuing..." : "+ Process Video"}
          </Button>
          <Button
            size="sm"
            variant="outline"
            onClick={() => navigate("/editor")}
            className="gap-1.5"
          >
            <Clapperboard className="h-4 w-4" />
            Open Editor
          </Button>
          <Button
            size="sm"
            variant="outline"
            onClick={() => navigate("/ai-brain")}
            className="gap-1.5"
          >
            <Brain className="h-4 w-4" />
            AI Brain
          </Button>
          <Button
            size="icon"
            variant="ghost"
            onClick={loadOverview}
            disabled={loading}
            title="Refresh Studio Overview"
          >
            <RefreshCw className={`h-4 w-4 ${loading ? "animate-spin" : ""}`} />
          </Button>
        </div>
      </div>

      {/* Noir Bento 2x2 Grid */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        {/* Bento Tile 1 — Pending Review & Per-Game Triage */}
        <Card data-testid="studio-overview-pending" className={BENTO_CARD}>
          <CardHeader className="pb-3 flex flex-row items-start justify-between space-y-0">
            <div>
              <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                Pending Review &amp; Per-Game Triage
              </p>
              <CardTitle className="mt-1.5 flex items-baseline gap-2.5">
                <span className="text-4xl font-bold tabular-nums tracking-tight text-amber-300">
                  {counts.pending_review}
                </span>
                <span className="text-sm font-normal text-muted-foreground">
                  clips awaiting review
                </span>
              </CardTitle>
            </div>
            <Badge
              variant="outline"
              className="border-amber-500/40 bg-amber-500/10 text-amber-300 text-[11px]"
            >
              Queue
            </Badge>
          </CardHeader>
          <CardContent className="space-y-4">
            {pendingByGame.length > 0 ? (
              <div className="flex flex-wrap gap-2">
                {pendingByGame.map((entry) => (
                  <button
                    key={entry.game_id}
                    type="button"
                    onClick={() =>
                      navigate(`/review?game=${encodeURIComponent(entry.game_id)}`)
                    }
                    className="inline-flex items-center gap-1.5 rounded-full border border-border/80 bg-muted/40 hover:bg-primary/15 hover:border-primary/50 px-3 py-1 text-xs font-medium text-foreground transition-colors cursor-pointer"
                  >
                    <span>{entry.game_name || formatGameLabel(entry.game_id)}</span>
                    <span className="text-amber-300 tabular-nums font-semibold">
                      ({entry.count})
                    </span>
                  </button>
                ))}
              </div>
            ) : (
              <p className="text-xs text-muted-foreground">
                {counts.pending_review > 0
                  ? "Clips are queued and ready to grade in Review."
                  : "All caught up — no pending clips in the queue."}
              </p>
            )}

            <div className="pt-1 flex items-center justify-between">
              <span className="text-xs text-muted-foreground">
                Click any game pill to triage that game directly.
              </span>
              <Button
                size="sm"
                onClick={() => navigate("/review")}
                className="gap-1.5"
              >
                Start Review <ArrowRight className="h-3.5 w-3.5" />
              </Button>
            </div>
          </CardContent>
        </Card>

        {/* Bento Tile 2 — AI Calibration & Accuracy Sparkline */}
        <Card data-testid="studio-overview-calibration" className={BENTO_CARD}>
          <CardHeader className="pb-3 flex flex-row items-start justify-between space-y-0">
            <div>
              <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                AI Calibration &amp; Accuracy
              </p>
              <CardTitle className="mt-1.5 flex items-baseline gap-2.5">
                <span className="text-4xl font-bold tabular-nums tracking-tight text-cyan-300">
                  {derivedAgreementPct}%
                </span>
                <span className="text-sm font-normal text-muted-foreground">
                  AI agreement ({totalGraded} graded)
                </span>
              </CardTitle>
            </div>
            <Badge
              variant="outline"
              className="border-cyan-500/40 bg-cyan-500/10 text-cyan-300 text-[11px] gap-1"
            >
              <Sparkles className="h-3 w-3" />
              Live Loop
            </Badge>
          </CardHeader>
          <CardContent className="space-y-3">
            <div className="rounded-lg border border-border/60 bg-background/60 p-3">
              {trendPoints.length > 0 ? (
                <svg
                  viewBox="0 0 280 68"
                  className="w-full h-16 overflow-visible"
                  role="img"
                  aria-label="Rolling Approval and AI Agreement sparkline"
                >
                  <line
                    x1="6"
                    y1="34"
                    x2="274"
                    y2="34"
                    stroke="rgba(148, 163, 184, 0.2)"
                    strokeDasharray="3 3"
                  />
                  {approvalPath && (
                    <path
                      d={approvalPath}
                      fill="none"
                      stroke="#34d399"
                      strokeWidth="2"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    />
                  )}
                  {agreementPath && (
                    <path
                      d={agreementPath}
                      fill="none"
                      stroke="#22d3ee"
                      strokeWidth="2.25"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    />
                  )}
                </svg>
              ) : (
                <div className="h-16 flex items-center justify-center text-xs text-muted-foreground">
                  Grade clips in Review to populate rolling Approval &amp; Agreement telemetry.
                </div>
              )}
              <div className="mt-2 flex items-center gap-4 text-[11px] text-muted-foreground">
                <span className="inline-flex items-center gap-1.5">
                  <span className="h-2 w-2 rounded-full bg-cyan-400" />
                  AI Agreement %
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="h-2 w-2 rounded-full bg-emerald-400" />
                  Approval %
                </span>
              </div>
            </div>

            <div className="flex items-center justify-end">
              <Button
                size="sm"
                variant="outline"
                onClick={() => navigate("/ai-brain")}
                className="gap-1.5"
              >
                Open AI Brain <ArrowRight className="h-3.5 w-3.5" />
              </Button>
            </div>
          </CardContent>
        </Card>

        {/* Bento Tile 3 — Voiceprint & Captions */}
        <Card data-testid="studio-overview-voice" className={BENTO_CARD}>
          <CardHeader className="pb-3 flex flex-row items-center justify-between space-y-0">
            <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
              Voiceprint &amp; Captions
            </p>
            <Badge
              variant="outline"
              className="border-border/80 bg-muted/40 text-[11px] text-foreground"
            >
              Me = Cyan · Squad = Amber
            </Badge>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="flex items-center gap-4">
              <VoiceOrbEmblem enrolled={voiceStatus.enrolled} />
              <div className="min-w-0 flex-1 space-y-1">
                <div className="flex items-center gap-2">
                  <Mic
                    className={`h-4 w-4 ${
                      voiceStatus.enrolled ? "text-cyan-400" : "text-muted-foreground"
                    }`}
                  />
                  <span className="text-base font-semibold">
                    {voiceStatus.enrolled ? "Voiceprint Enrolled" : "Not Enrolled"}
                  </span>
                </div>
                <p className="text-xs text-muted-foreground">
                  {voiceStatus.enrolled
                    ? `Active speaker diarization${
                        typeof voiceStatus.sample_duration_s === "number"
                          ? ` (${voiceStatus.sample_duration_s.toFixed(1)}s sample)`
                          : ""
                      } — your voice highlights in cyan while squadmates render in amber.`
                    : "Enroll a 10s voice sample in Settings so captions distinguish your callouts from squadmates."}
                </p>
              </div>
            </div>

            <div className="flex items-center justify-end">
              <Button
                size="sm"
                variant="outline"
                onClick={() => navigate("/settings")}
                className="gap-1.5"
              >
                Configure Voice <ArrowRight className="h-3.5 w-3.5" />
              </Button>
            </div>
          </CardContent>
        </Card>

        {/* Bento Tile 4 — Library & Posting Snapshot */}
        <Card className={BENTO_CARD}>
          <CardHeader className="pb-3 flex flex-row items-center justify-between space-y-0">
            <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
              Library &amp; Posting Snapshot
            </p>
            <Badge variant="secondary" className="text-[11px]">
              Studio Metrics
            </Badge>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
              <div className="rounded-lg border border-border/60 bg-background/60 p-3">
                <p className="text-[11px] text-muted-foreground">Total Clips</p>
                <p className="mt-1 text-2xl font-bold tabular-nums">{counts.total}</p>
              </div>
              <div className="rounded-lg border border-border/60 bg-background/60 p-3">
                <p className="text-[11px] text-muted-foreground">Approved</p>
                <p className="mt-1 text-2xl font-bold tabular-nums text-emerald-400">
                  {counts.approved}
                </p>
              </div>
              <div className="rounded-lg border border-border/60 bg-background/60 p-3">
                <p className="text-[11px] text-muted-foreground">Rejected</p>
                <p className="mt-1 text-2xl font-bold tabular-nums text-rose-400">
                  {counts.rejected}
                </p>
              </div>
              <div className="rounded-lg border border-border/60 bg-background/60 p-3">
                <p className="text-[11px] text-muted-foreground">Posted</p>
                <p className="mt-1 text-2xl font-bold tabular-nums text-sky-400">
                  {counts.posted}
                </p>
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-end gap-2">
              <Button
                size="sm"
                variant="outline"
                onClick={() => navigate("/clips")}
                className="gap-1.5"
              >
                <Film className="h-3.5 w-3.5" />
                Clip Library
              </Button>
              <Button
                size="sm"
                variant="outline"
                onClick={() => navigate("/distribution")}
                className="gap-1.5"
              >
                <Send className="h-3.5 w-3.5" />
                Posting Hub
              </Button>
            </div>
          </CardContent>
        </Card>

        {/* Bento Tile 5 — Whop Campaigns & Quick Meme Studio */}
        <Card data-testid="studio-overview-whop" className={`${BENTO_CARD} lg:col-span-2 overflow-hidden relative`}>
          <div
            aria-hidden="true"
            className="pointer-events-none absolute inset-0 bg-gradient-to-r from-emerald-500/10 via-transparent to-amber-500/10"
          />
          <CardHeader className="pb-3 flex flex-row items-center justify-between space-y-0 relative">
            <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
              Whop Campaigns &amp; Quick Meme Studio
            </p>
            <Badge variant="outline" className="gap-1 border-emerald-500/40 text-emerald-300 text-[11px]">
              <Trophy className="h-3 w-3" />
              Content Rewards
            </Badge>
          </CardHeader>
          <CardContent className="relative flex flex-wrap items-center justify-between gap-4">
            <p className="text-sm text-muted-foreground max-w-xl">
              Browse paid clipping campaigns, check a clip against CPM payout rules, and submit within the 30-minute window — or jump straight into the meme editor to make a transformative edit.
            </p>
            <div className="flex flex-wrap items-center gap-2">
              <Button
                size="sm"
                data-testid="studio-whop-open"
                onClick={() => navigate("/whop")}
                className="gap-1.5"
              >
                <Trophy className="h-3.5 w-3.5" />
                Whop Campaigns
              </Button>
              <Button
                size="sm"
                variant="outline"
                data-testid="studio-meme-open"
                onClick={() => navigate("/editor")}
                className="gap-1.5"
              >
                <Laugh className="h-3.5 w-3.5" />
                Quick Meme Studio
              </Button>
            </div>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
