import { useState, useEffect, useCallback, useMemo } from "react";
import { invoke } from "@tauri-apps/api/core";
import {
  Activity,
  Brain,
  CheckCircle2,
  Cpu,
  FileDiff,
  History,
  MessageSquareText,
  Play,
  RefreshCw,
  RotateCcw,
  Scale,
  Sparkles,
  ThumbsDown,
  ThumbsUp,
  XCircle,
} from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Separator } from "@/components/ui/separator";

interface GameSkillInfo {
  game_id: string;
  game_name: string;
  genre: string;
  version: number;
  path: string;
  content: string;
  history_count: number;
  feedback_since_evolution: number;
  updated_at: string;
}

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

interface SignalWeights {
  audio_scale?: number;
  motion_scale?: number;
  scene_scale?: number;
  reaction_scale?: number;
  score_bias?: number;
  standalone_bar_shift?: number;
}

interface SignalBreakdownItem {
  signal: string;
  approved: number;
  rejected: number;
  scale?: number;
}

interface RecentCritique {
  id?: string;
  clip_id?: string;
  title?: string | null;
  game_id?: string | null;
  action: string;
  score?: number | null;
  composite_score?: number | null;
  rationale_agreed?: boolean | null;
  written_reason?: string | null;
  feedback_at?: string | null;
}

interface AiFeedbackDashboardResponse {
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
  signal_weights?: SignalWeights;
  signal_breakdown?: unknown;
  recent_critiques?: RecentCritique[];
  critiques?: RecentCritique[];
  approved_examples?: RecentCritique[];
  rejected_examples?: RecentCritique[];
  stats?: {
    total_approved?: number;
    total_rejected?: number;
    total_agreed?: number;
    total_disagreed?: number;
    agreement_pct?: number;
    approval_pct?: number;
  };
}

interface AgentStageReport {
  agent?: string;
  role?: string;
  summary?: string;
  findings?: string[];
  details?: string;
}

interface WeightDiffEntry {
  key: string;
  before?: number | string;
  after?: number | string;
  delta?: number | string;
}

interface AgenticRevisionProposal {
  game_id: string;
  game_name?: string;
  current_version?: number;
  proposed_version?: number;
  signal_auditor?: AgentStageReport | string;
  context_critic?: AgentStageReport | string;
  rubric_architect?: AgentStageReport | string;
  backtest_judge?: AgentStageReport | string;
  agents?: AgentStageReport[];
  backtest?: {
    before_accuracy_pct?: number;
    after_accuracy_pct?: number;
    delta_pct?: number;
    evaluated_clips?: number;
    verdict?: string;
  };
  backtest_before_pct?: number;
  backtest_after_pct?: number;
  before_accuracy_pct?: number;
  after_accuracy_pct?: number;
  accuracy_before?: number;
  accuracy_after?: number;
  weight_diff?: WeightDiffEntry[] | Record<string, { before?: number; after?: number; delta?: number }>;
  weight_diffs?: WeightDiffEntry[] | Record<string, { before?: number; after?: number; delta?: number }>;
  added_keywords?: string[];
  removed_keywords?: string[];
  keyword_diff?: {
    added?: string[];
    removed?: string[];
    [section: string]: string[] | { added?: string[]; removed?: string[] } | undefined;
  };
  proposed_content?: string;
  proposed_markdown?: string;
  content?: string;
  changes_summary?: string;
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
        if (!gameId) return null;
        return {
          game_id: gameId,
          game_name: typeof rec.game_name === "string" ? rec.game_name : undefined,
          count: Number.isFinite(count) ? count : 0,
        };
      })
      .filter((x): x is PendingGameEntry => x !== null);
  }
  if (raw && typeof raw === "object") {
    return Object.entries(raw as Record<string, unknown>)
      .map(([game_id, val]) => ({
        game_id,
        count: Number(val ?? 0),
      }))
      .filter((x) => Boolean(x.game_id));
  }
  return [];
}

function toPct(val: number | undefined): number {
  if (typeof val !== "number" || !Number.isFinite(val)) return 0;
  return val <= 1 && val > 0 ? Math.round(val * 100) : Math.round(Math.max(0, Math.min(100, val)));
}

function buildLinePath(values: number[], width: number, height: number, padX = 28, padY = 16): string {
  if (values.length === 0) return "";
  if (values.length === 1) {
    const y = height - padY - (values[0] / 100) * (height - padY * 2);
    return `M ${padX} ${y.toFixed(1)} L ${(width - padX).toFixed(1)} ${y.toFixed(1)}`;
  }
  const usableW = width - padX * 2;
  const usableH = height - padY * 2;
  return values
    .map((v, idx) => {
      const x = padX + (idx / (values.length - 1)) * usableW;
      const clamped = Math.max(0, Math.min(100, v));
      const y = height - padY - (clamped / 100) * usableH;
      return `${idx === 0 ? "M" : "L"} ${x.toFixed(1)} ${y.toFixed(1)}`;
    })
    .join(" ");
}

function normalizeSignalBreakdown(raw: unknown): SignalBreakdownItem[] {
  if (Array.isArray(raw)) {
    return raw
      .map((item): SignalBreakdownItem | null => {
        if (!item || typeof item !== "object") return null;
        const rec = item as Record<string, unknown>;
        const signal = String(rec.signal ?? rec.name ?? rec.signal_type ?? "").trim();
        if (!signal) return null;
        return {
          signal,
          approved: Number(rec.approved ?? rec.approved_count ?? 0) || 0,
          rejected: Number(rec.rejected ?? rec.rejected_count ?? 0) || 0,
          scale: typeof rec.scale === "number" ? rec.scale : undefined,
        };
      })
      .filter((x): x is SignalBreakdownItem => x !== null);
  }
  if (raw && typeof raw === "object") {
    return Object.entries(raw as Record<string, unknown>).map(([signal, val]) => {
      if (val && typeof val === "object") {
        const rec = val as Record<string, unknown>;
        return {
          signal,
          approved: Number(rec.approved ?? rec.approved_count ?? 0) || 0,
          rejected: Number(rec.rejected ?? rec.rejected_count ?? 0) || 0,
          scale: typeof rec.scale === "number" ? rec.scale : undefined,
        };
      }
      return { signal, approved: Number(val) || 0, rejected: 0 };
    });
  }
  return [];
}

function extractAgentText(stage: AgentStageReport | string | undefined, fallback: string): {
  summary: string;
  findings: string[];
} {
  if (!stage) return { summary: fallback, findings: [] };
  if (typeof stage === "string") return { summary: stage, findings: [] };
  return {
    summary: stage.summary || stage.details || fallback,
    findings: Array.isArray(stage.findings) ? stage.findings : [],
  };
}

function normalizeWeightDiffs(
  raw: AgenticRevisionProposal["weight_diffs"]
): WeightDiffEntry[] {
  if (!raw) return [];
  if (Array.isArray(raw)) return raw;
  return Object.entries(raw).map(([key, val]) => ({
    key,
    before: val?.before,
    after: val?.after,
    delta: val?.delta,
  }));
}

export function AiBrain() {
  const [selectedGame, setSelectedGame] = useState<string>("");
  const [loading, setLoading] = useState<boolean>(true);
  const [gameSkills, setGameSkills] = useState<GameSkillInfo[]>([]);
  const [pendingGames, setPendingGames] = useState<PendingGameEntry[]>([]);
  const [dashboard, setDashboard] = useState<AiFeedbackDashboardResponse | null>(null);

  const [runningRevision, setRunningRevision] = useState<boolean>(false);
  const [applyingProposal, setApplyingProposal] = useState<boolean>(false);
  const [revertingSkill, setRevertingSkill] = useState<boolean>(false);
  const [proposal, setProposal] = useState<AgenticRevisionProposal | null>(null);
  const [proposalDraft, setProposalDraft] = useState<string>("");

  const loadMetadata = useCallback(async () => {
    const [skillsRes, pendingRes] = await Promise.all([
      invoke<GameSkillInfo[]>("list_game_skills").catch(() => []),
      invoke<unknown>("get_pending_counts_by_game").catch(() => []),
    ]);
    setGameSkills(Array.isArray(skillsRes) ? skillsRes : []);
    setPendingGames(normalizePendingGames(pendingRes));
  }, []);

  const loadDashboard = useCallback(async (gameId: string) => {
    setLoading(true);
    try {
      const res = await invoke<AiFeedbackDashboardResponse>("get_ai_feedback_dashboard", {
        gameId: gameId || null,
      }).catch(() => null);
      setDashboard(res);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadMetadata();
  }, [loadMetadata]);

  useEffect(() => {
    loadDashboard(selectedGame);
  }, [selectedGame, loadDashboard]);

  const gameOptions = useMemo(() => {
    const map = new Map<string, string>();
    for (const skill of gameSkills) {
      map.set(skill.game_id, skill.game_name || formatGameLabel(skill.game_id));
    }
    for (const p of pendingGames) {
      if (!map.has(p.game_id)) {
        map.set(p.game_id, p.game_name || formatGameLabel(p.game_id));
      }
    }
    return Array.from(map.entries())
      .map(([id, label]) => ({ id, label }))
      .sort((a, b) => a.label.localeCompare(b.label));
  }, [gameSkills, pendingGames]);

  const activeSkill = useMemo(() => {
    if (!selectedGame) return null;
    return gameSkills.find((s) => s.game_id === selectedGame) ?? null;
  }, [gameSkills, selectedGame]);

  const revisionTargetGameId = selectedGame || gameOptions[0]?.id || "league";
  const revisionTargetSkill =
    gameSkills.find((s) => s.game_id === revisionTargetGameId) ?? null;

  const handleRunRevision = async () => {
    if (runningRevision) return;
    setRunningRevision(true);
    try {
      const res = await invoke<AgenticRevisionProposal>("run_agentic_skill_revision", {
        gameId: revisionTargetGameId,
      });
      setProposal(res);
      const md = res.proposed_content ?? res.proposed_markdown ?? res.content ?? "";
      setProposalDraft(md);
      toast.success(
        `4-Agent Revision Proposal ready for ${formatGameLabel(revisionTargetGameId)} — review before applying`
      );
    } catch (e) {
      toast.error(`4-Agent Revision failed: ${e}`);
    } finally {
      setRunningRevision(false);
    }
  };

  const handleApproveProposal = async () => {
    if (!proposal || applyingProposal) return;
    setApplyingProposal(true);
    try {
      const targetId = proposal.game_id || revisionTargetGameId;
      await invoke("apply_agentic_skill_proposal", {
        gameId: targetId,
        proposedMarkdown: proposalDraft,
      });
      toast.success(
        `Applied Skill v${(proposal.current_version ?? revisionTargetSkill?.version ?? 1) + 1} for ${formatGameLabel(targetId)}`
      );
      setProposal(null);
      setProposalDraft("");
      await Promise.all([loadMetadata(), loadDashboard(selectedGame)]);
    } catch (e) {
      toast.error(`Failed to apply skill proposal: ${e}`);
    } finally {
      setApplyingProposal(false);
    }
  };

  const handleDiscardProposal = () => {
    setProposal(null);
    setProposalDraft("");
    toast.info("Proposal discarded — active skill unchanged");
  };

  const handleRevertSkill = async () => {
    if (!revisionTargetGameId || revertingSkill) return;
    setRevertingSkill(true);
    try {
      const reverted = await invoke<GameSkillInfo>("revert_game_skill", {
        gameId: revisionTargetGameId,
      });
      toast.success(
        `Reverted ${reverted.game_name || formatGameLabel(revisionTargetGameId)} to v${reverted.version}`
      );
      await Promise.all([loadMetadata(), loadDashboard(selectedGame)]);
    } catch (e) {
      toast.error(`Revert failed: ${e}`);
    } finally {
      setRevertingSkill(false);
    }
  };

  // Derived Telemetry
  const totalApproved = dashboard?.approved_count ?? dashboard?.stats?.total_approved ?? 0;
  const totalRejected = dashboard?.rejected_count ?? dashboard?.stats?.total_rejected ?? 0;
  const totalAgreed = dashboard?.agreed_count ?? dashboard?.stats?.total_agreed ?? 0;
  const totalDisagreed = dashboard?.disagreed_count ?? dashboard?.stats?.total_disagreed ?? 0;

  const totalGraded =
    dashboard?.total_graded ?? dashboard?.total_feedback ?? totalApproved + totalRejected;

  const agreementPct =
    dashboard?.agreement_pct ??
    dashboard?.stats?.agreement_pct ??
    (typeof dashboard?.agreement_rate === "number"
      ? toPct(dashboard.agreement_rate)
      : totalAgreed + totalDisagreed > 0
        ? Math.round((totalAgreed / (totalAgreed + totalDisagreed)) * 100)
        : 0);

  const approvalPct =
    dashboard?.approval_pct ??
    dashboard?.stats?.approval_pct ??
    (typeof dashboard?.approval_rate === "number"
      ? toPct(dashboard.approval_rate)
      : totalApproved + totalRejected > 0
        ? Math.round((totalApproved / (totalApproved + totalRejected)) * 100)
        : 0);

  const trendPoints: TrendPoint[] =
    dashboard?.trend_points ?? dashboard?.trend ?? dashboard?.trends ?? dashboard?.rolling_trend ?? [];
  const approvalSeries = trendPoints.map((p) => toPct(p.approval_pct ?? p.approval_rate));
  const agreementSeries = trendPoints.map((p) => toPct(p.agreement_pct ?? p.agreement_rate));

  const weights: SignalWeights = dashboard?.signal_weights ?? {};
  const signalBreakdown = normalizeSignalBreakdown(dashboard?.signal_breakdown);

  const recentCritiques: RecentCritique[] = useMemo(() => {
    if (Array.isArray(dashboard?.recent_critiques)) return dashboard.recent_critiques;
    if (Array.isArray(dashboard?.critiques)) return dashboard.critiques;
    const merged = [
      ...(Array.isArray(dashboard?.approved_examples) ? dashboard.approved_examples : []),
      ...(Array.isArray(dashboard?.rejected_examples) ? dashboard.rejected_examples : []),
    ];
    return merged.slice(0, 12);
  }, [dashboard]);

  // 4-Agent Cards derived from proposal
  const agent1 = extractAgentText(
    proposal?.signal_auditor ?? proposal?.agents?.[0],
    "Audits per-signal lift across audio peaks, motion bursts, scene cuts, and voice reactions."
  );
  const agent2 = extractAgentText(
    proposal?.context_critic ?? proposal?.agents?.[1],
    "Reviews human written critiques and transcripts to isolate standalone vs montage misfires."
  );
  const agent3 = extractAgentText(
    proposal?.rubric_architect ?? proposal?.agents?.[2],
    "Synthesizes updated scoring rules, weight adjustments, and game-specific keywords."
  );
  const agent4 = extractAgentText(
    proposal?.backtest_judge ?? proposal?.agents?.[3],
    "Backtests the proposed rubric against historical graded clips before human approval."
  );

  const beforeAcc = toPct(
    proposal?.backtest?.before_accuracy_pct ??
      proposal?.backtest_before_pct ??
      proposal?.before_accuracy_pct ??
      proposal?.accuracy_before
  );
  const afterAcc = toPct(
    proposal?.backtest?.after_accuracy_pct ??
      proposal?.backtest_after_pct ??
      proposal?.after_accuracy_pct ??
      proposal?.accuracy_after
  );
  const accDelta = afterAcc - beforeAcc;

  const weightDiffs = normalizeWeightDiffs(proposal?.weight_diff ?? proposal?.weight_diffs);
  const { addedKeywords, removedKeywords } = useMemo(() => {
    const added: string[] = [];
    const removed: string[] = [];
    if (Array.isArray(proposal?.added_keywords)) added.push(...proposal.added_keywords);
    if (Array.isArray(proposal?.removed_keywords)) removed.push(...proposal.removed_keywords);
    const kd = proposal?.keyword_diff;
    if (kd && typeof kd === "object") {
      if (Array.isArray(kd.added)) added.push(...kd.added);
      if (Array.isArray(kd.removed)) removed.push(...kd.removed);
      for (const [k, v] of Object.entries(kd)) {
        if (k === "added" || k === "removed" || !v || Array.isArray(v)) continue;
        if (Array.isArray(v.added)) added.push(...v.added);
        if (Array.isArray(v.removed)) removed.push(...v.removed);
      }
    }
    return {
      addedKeywords: Array.from(new Set(added)),
      removedKeywords: Array.from(new Set(removed)),
    };
  }, [proposal]);
  const nextVersionNumber =
    proposal?.proposed_version ??
    (proposal?.current_version ?? revisionTargetSkill?.version ?? 1) + 1;

  const learnedWeightTiles = [
    {
      label: "Audio",
      value: `${(weights.audio_scale ?? 1.0).toFixed(2)}x`,
      tone:
        (weights.audio_scale ?? 1) > 1.02
          ? "text-emerald-400"
          : (weights.audio_scale ?? 1) < 0.98
            ? "text-amber-400"
            : "text-foreground",
    },
    {
      label: "Motion",
      value: `${(weights.motion_scale ?? 1.0).toFixed(2)}x`,
      tone:
        (weights.motion_scale ?? 1) > 1.02
          ? "text-emerald-400"
          : (weights.motion_scale ?? 1) < 0.98
            ? "text-amber-400"
            : "text-foreground",
    },
    {
      label: "Scene",
      value: `${(weights.scene_scale ?? 1.0).toFixed(2)}x`,
      tone:
        (weights.scene_scale ?? 1) > 1.02
          ? "text-emerald-400"
          : (weights.scene_scale ?? 1) < 0.98
            ? "text-amber-400"
            : "text-foreground",
    },
    {
      label: "Reaction",
      value: `${(weights.reaction_scale ?? 1.0).toFixed(2)}x`,
      tone:
        (weights.reaction_scale ?? 1) > 1.02
          ? "text-emerald-400"
          : (weights.reaction_scale ?? 1) < 0.98
            ? "text-amber-400"
            : "text-foreground",
    },
    {
      label: "Score Bias",
      value: `${(weights.score_bias ?? 0) >= 0 ? "+" : ""}${(weights.score_bias ?? 0).toFixed(1)}`,
      tone:
        (weights.score_bias ?? 0) > 0
          ? "text-emerald-400"
          : (weights.score_bias ?? 0) < 0
            ? "text-rose-400"
            : "text-foreground",
    },
    {
      label: "Standalone Shift",
      value: `+${(weights.standalone_bar_shift ?? 0).toFixed(1)}`,
      tone: (weights.standalone_bar_shift ?? 0) > 0 ? "text-cyan-300" : "text-foreground",
    },
  ];

  return (
    <div className="space-y-6 pb-8">
      {/* Header & Game Selector */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight flex items-center gap-2.5">
            <Brain className="h-6 w-6 text-cyan-400" />
            AI Brain
          </h1>
          <p className="text-sm text-muted-foreground mt-0.5">
            Live feedback loops, learned signal weights, and human-gated 4-agent game skill revision.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <select
            aria-label="Filter AI Brain by game"
            value={selectedGame}
            onChange={(e) => {
              setSelectedGame(e.target.value);
              setProposal(null);
              setProposalDraft("");
            }}
            className="h-9 rounded-md border border-border bg-card px-3 text-sm text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
          >
            <option value="">All Games</option>
            {gameOptions.map((g) => (
              <option key={g.id} value={g.id}>
                {g.label}
              </option>
            ))}
          </select>
          <Button
            size="icon"
            variant="outline"
            onClick={() => {
              loadMetadata();
              loadDashboard(selectedGame);
            }}
            disabled={loading}
            title="Refresh AI Brain telemetry"
          >
            <RefreshCw className={`h-4 w-4 ${loading ? "animate-spin" : ""}`} />
          </Button>
        </div>
      </div>

      {/* Live AI Tuning Telemetry & Trend Sparkline */}
      <section data-testid="ai-brain-trends" className="space-y-4">
        {/* 4 KPI Cards */}
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
          <Card className={BENTO_CARD}>
            <CardContent className="p-4">
              <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                Human Agreement %
              </p>
              <p className="mt-1.5 text-3xl font-bold tabular-nums text-cyan-300">
                {agreementPct}%
              </p>
              <p className="mt-1 text-[11px] text-muted-foreground">
                {totalAgreed} agreed · {totalDisagreed} disagreed
              </p>
            </CardContent>
          </Card>

          <Card className={BENTO_CARD}>
            <CardContent className="p-4">
              <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                Approval Rate %
              </p>
              <p className="mt-1.5 text-3xl font-bold tabular-nums text-emerald-400">
                {approvalPct}%
              </p>
              <p className="mt-1 text-[11px] text-muted-foreground">
                {totalApproved} approved · {totalRejected} rejected
              </p>
            </CardContent>
          </Card>

          <Card className={BENTO_CARD}>
            <CardContent className="p-4">
              <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                Total Graded Clips
              </p>
              <p className="mt-1.5 text-3xl font-bold tabular-nums">{totalGraded}</p>
              <p className="mt-1 text-[11px] text-muted-foreground">
                {selectedGame ? formatGameLabel(selectedGame) : "Across all games"}
              </p>
            </CardContent>
          </Card>

          <Card className={BENTO_CARD}>
            <CardContent className="p-4">
              <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                Active Game Skill
              </p>
              <p className="mt-1.5 text-3xl font-bold tabular-nums text-amber-300">
                {activeSkill
                  ? `v${activeSkill.version}`
                  : revisionTargetSkill
                    ? `v${revisionTargetSkill.version}`
                    : "v1"}
              </p>
              <p className="mt-1 text-[11px] text-muted-foreground truncate">
                {activeSkill
                  ? `${activeSkill.game_name} (${activeSkill.history_count} prior)`
                  : `${gameSkills.length} game skills active`}
              </p>
            </CardContent>
          </Card>
        </div>

        {/* Dual-line Trend Chart + Signal Performance & Learned Weights */}
        <div className="grid grid-cols-1 xl:grid-cols-12 gap-4">
          {/* Dual-Line SVG Trend Chart */}
          <Card className={`${BENTO_CARD} xl:col-span-7`}>
            <CardHeader className="pb-2 flex flex-row items-center justify-between space-y-0">
              <CardTitle className="text-sm font-semibold flex items-center gap-2">
                <Activity className="h-4 w-4 text-cyan-400" />
                Rolling Approval &amp; AI Agreement Trend
              </CardTitle>
              <div className="flex items-center gap-3 text-[11px] text-muted-foreground">
                <span className="inline-flex items-center gap-1.5">
                  <span className="h-2 w-2 rounded-full bg-cyan-400" />
                  Agreement %
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="h-2 w-2 rounded-full bg-emerald-400" />
                  Approval %
                </span>
              </div>
            </CardHeader>
            <CardContent>
              <div className="rounded-lg border border-border/60 bg-background/60 p-3">
                {trendPoints.length > 0 ? (
                  <svg
                    viewBox="0 0 560 180"
                    className="w-full h-44 overflow-visible"
                    role="img"
                    aria-label="Rolling Approval and AI Agreement chart"
                  >
                    {[0, 50, 100].map((pct) => {
                      const y = 180 - 16 - (pct / 100) * (180 - 32);
                      return (
                        <g key={pct}>
                          <line
                            x1="28"
                            y1={y}
                            x2="532"
                            y2={y}
                            stroke="rgba(148, 163, 184, 0.18)"
                            strokeDasharray={pct === 50 ? "4 4" : undefined}
                          />
                          <text
                            x="4"
                            y={y + 3}
                            fill="rgba(148, 163, 184, 0.7)"
                            fontSize="10"
                          >
                            {pct}%
                          </text>
                        </g>
                      );
                    })}
                    <path
                      d={buildLinePath(approvalSeries, 560, 180)}
                      fill="none"
                      stroke="#34d399"
                      strokeWidth="2.25"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    />
                    <path
                      d={buildLinePath(agreementSeries, 560, 180)}
                      fill="none"
                      stroke="#22d3ee"
                      strokeWidth="2.5"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    />
                  </svg>
                ) : (
                  <div className="h-44 flex flex-col items-center justify-center text-center text-xs text-muted-foreground gap-1">
                    <p>No rolling trend points yet.</p>
                    <p>Approve or reject clips in Review to watch agreement calibrate over time.</p>
                  </div>
                )}
              </div>
            </CardContent>
          </Card>

          {/* Signal Performance & Learned Weights */}
          <Card className={`${BENTO_CARD} xl:col-span-5`}>
            <CardHeader className="pb-2">
              <CardTitle className="text-sm font-semibold flex items-center gap-2">
                <Scale className="h-4 w-4 text-amber-400" />
                Signal Performance &amp; Learned Weights
              </CardTitle>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="grid grid-cols-3 gap-2">
                {learnedWeightTiles.map((tile) => (
                  <div
                    key={tile.label}
                    className="rounded-lg border border-border/60 bg-background/60 px-2.5 py-2"
                  >
                    <p className="text-[10px] uppercase tracking-wider text-muted-foreground">
                      {tile.label}
                    </p>
                    <p className={`mt-0.5 text-base font-bold tabular-nums ${tile.tone}`}>
                      {tile.value}
                    </p>
                  </div>
                ))}
              </div>

              <div className="space-y-2">
                <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                  Per-Signal Approved vs Rejected
                </p>
                {signalBreakdown.length > 0 ? (
                  <div className="space-y-2">
                    {signalBreakdown.map((item) => {
                      const total = Math.max(1, item.approved + item.rejected);
                      const appPct = Math.round((item.approved / total) * 100);
                      const rejPct = 100 - appPct;
                      return (
                        <div key={item.signal} className="space-y-1">
                          <div className="flex items-center justify-between text-xs">
                            <span className="font-medium capitalize">
                              {item.signal.replace(/[_-]+/g, " ")}
                            </span>
                            <span className="text-[11px] text-muted-foreground tabular-nums">
                              <span className="text-emerald-400">{item.approved} app</span>
                              {" · "}
                              <span className="text-rose-400">{item.rejected} rej</span>
                            </span>
                          </div>
                          <div className="h-2 w-full rounded-full bg-muted overflow-hidden flex">
                            <div
                              className="h-full bg-emerald-500/85"
                              style={{ width: `${appPct}%` }}
                            />
                            <div
                              className="h-full bg-rose-500/80"
                              style={{ width: `${rejPct}%` }}
                            />
                          </div>
                        </div>
                      );
                    })}
                  </div>
                ) : (
                  <p className="text-xs text-muted-foreground">
                    Per-signal approved/rejected bars appear once graded clips have signal telemetry.
                  </p>
                )}
              </div>
            </CardContent>
          </Card>
        </div>
      </section>

      {/* On-Command 4-Agent Circular Skill Revision */}
      <Card data-testid="agentic-revision-panel" className={BENTO_CARD}>
        <CardHeader className="pb-3 flex flex-wrap flex-row items-center justify-between gap-3 space-y-0">
          <div>
            <CardTitle className="text-base font-semibold flex items-center gap-2">
              <Cpu className="h-4 w-4 text-cyan-400" />
              4-Agent Circular Skill Revision
              <Badge variant="outline" className="text-[11px] ml-1">
                Target: {formatGameLabel(revisionTargetGameId)}
              </Badge>
            </CardTitle>
            <p className="text-xs text-muted-foreground mt-1">
              Runs 4 specialist agents in sequence to audit signals, critique transcripts, draft a rubric, and backtest accuracy. Nothing is saved until you explicitly approve.
            </p>
          </div>
          <Button
            data-testid="run-agentic-revision-btn"
            onClick={handleRunRevision}
            disabled={runningRevision}
            className="gap-2"
          >
            {runningRevision ? (
              <RefreshCw className="h-4 w-4 animate-spin" />
            ) : (
              <Play className="h-4 w-4" />
            )}
            {runningRevision ? "Running 4-Agent Cycle..." : "Run 4-Agent AI Revision Cycle"}
          </Button>
        </CardHeader>

        <CardContent className="space-y-5">
          {/* 4 Specialist Agent Cards */}
          <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-3">
            <div className="rounded-lg border border-border/70 bg-background/60 p-3.5 space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold text-cyan-300">
                  1. Signal Auditor
                </span>
                <Badge variant="secondary" className="text-[10px]">
                  Lift
                </Badge>
              </div>
              <p className="text-xs text-muted-foreground leading-relaxed">
                {agent1.summary}
              </p>
              {agent1.findings.length > 0 && (
                <ul className="space-y-1 text-[11px] text-foreground/90 list-disc pl-4">
                  {agent1.findings.slice(0, 3).map((f, idx) => (
                    <li key={idx}>{f}</li>
                  ))}
                </ul>
              )}
            </div>

            <div className="rounded-lg border border-border/70 bg-background/60 p-3.5 space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold text-amber-300">
                  2. Context &amp; Transcript Critic
                </span>
                <Badge variant="secondary" className="text-[10px]">
                  Comms
                </Badge>
              </div>
              <p className="text-xs text-muted-foreground leading-relaxed">
                {agent2.summary}
              </p>
              {agent2.findings.length > 0 && (
                <ul className="space-y-1 text-[11px] text-foreground/90 list-disc pl-4">
                  {agent2.findings.slice(0, 3).map((f, idx) => (
                    <li key={idx}>{f}</li>
                  ))}
                </ul>
              )}
            </div>

            <div className="rounded-lg border border-border/70 bg-background/60 p-3.5 space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold text-violet-300">
                  3. Rubric Architect
                </span>
                <Badge variant="secondary" className="text-[10px]">
                  Draft
                </Badge>
              </div>
              <p className="text-xs text-muted-foreground leading-relaxed">
                {agent3.summary}
              </p>
              {agent3.findings.length > 0 && (
                <ul className="space-y-1 text-[11px] text-foreground/90 list-disc pl-4">
                  {agent3.findings.slice(0, 3).map((f, idx) => (
                    <li key={idx}>{f}</li>
                  ))}
                </ul>
              )}
            </div>

            <div className="rounded-lg border border-border/70 bg-background/60 p-3.5 space-y-2">
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-semibold text-emerald-300">
                  4. Backtest Accuracy Judge
                </span>
                {proposal && (
                  <Badge
                    variant="outline"
                    className={`text-[10px] tabular-nums ${
                      accDelta >= 0
                        ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                        : "border-rose-500/40 bg-rose-500/15 text-rose-300"
                    }`}
                  >
                    {beforeAcc}% → {afterAcc}% ({accDelta >= 0 ? "+" : ""}
                    {accDelta}%)
                  </Badge>
                )}
              </div>
              <p className="text-xs text-muted-foreground leading-relaxed">
                {agent4.summary}
              </p>
              {agent4.findings.length > 0 && (
                <ul className="space-y-1 text-[11px] text-foreground/90 list-disc pl-4">
                  {agent4.findings.slice(0, 3).map((f, idx) => (
                    <li key={idx}>{f}</li>
                  ))}
                </ul>
              )}
            </div>
          </div>

          {/* Proposal Diff + Editable Markdown + Human-in-the-Loop Gate */}
          {proposal && (
            <div className="space-y-4 rounded-xl border border-cyan-500/35 bg-background/70 p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <FileDiff className="h-4 w-4 text-cyan-400" />
                  <h3 className="text-sm font-semibold">
                    Proposed Skill Diff &amp; Review Gate (v{nextVersionNumber})
                  </h3>
                </div>
                <Badge
                  variant="outline"
                  className="border-amber-500/40 bg-amber-500/10 text-amber-300 text-[11px]"
                >
                  Human Approval Required — Not Yet Saved
                </Badge>
              </div>

              {proposal.changes_summary && (
                <p className="text-xs text-muted-foreground">{proposal.changes_summary}</p>
              )}

              {/* Weight & Keyword Diff */}
              {(weightDiffs.length > 0 ||
                addedKeywords.length > 0 ||
                removedKeywords.length > 0) && (
                <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                  {weightDiffs.length > 0 && (
                    <div className="rounded-lg border border-border/60 bg-card/70 p-3 space-y-2">
                      <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                        Weight Diff
                      </p>
                      <div className="space-y-1 text-xs">
                        {weightDiffs.map((w) => (
                          <div
                            key={w.key}
                            className="flex items-center justify-between tabular-nums"
                          >
                            <span className="text-muted-foreground capitalize">
                              {w.key.replace(/[_-]+/g, " ")}
                            </span>
                            <span>
                              {String(w.before ?? "—")} →{" "}
                              <span className="font-semibold text-cyan-300">
                                {String(w.after ?? "—")}
                              </span>
                            </span>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  {(addedKeywords.length > 0 || removedKeywords.length > 0) && (
                    <div className="rounded-lg border border-border/60 bg-card/70 p-3 space-y-2">
                      <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                        Keyword Diff
                      </p>
                      <div className="flex flex-wrap gap-1.5">
                        {addedKeywords.map((kw) => (
                          <Badge
                            key={`add-${kw}`}
                            variant="outline"
                            className="border-emerald-500/40 bg-emerald-500/10 text-emerald-300 text-[11px]"
                          >
                            + {kw}
                          </Badge>
                        ))}
                        {removedKeywords.map((kw) => (
                          <Badge
                            key={`rem-${kw}`}
                            variant="outline"
                            className="border-rose-500/40 bg-rose-500/10 text-rose-300 text-[11px]"
                          >
                            - {kw}
                          </Badge>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              )}

              {/* Editable Proposed Markdown */}
              <div className="space-y-1.5">
                <label
                  htmlFor="proposed-skill-markdown"
                  className="text-xs font-medium text-muted-foreground"
                >
                  Proposed Skill Markdown (editable before approval)
                </label>
                <textarea
                  id="proposed-skill-markdown"
                  value={proposalDraft}
                  onChange={(e) => setProposalDraft(e.target.value)}
                  rows={10}
                  className="w-full rounded-lg border border-border bg-background px-3 py-2.5 font-mono text-xs text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
                />
              </div>

              <div className="flex flex-wrap items-center justify-end gap-2 pt-1">
                <Button
                  variant="outline"
                  size="sm"
                  onClick={handleDiscardProposal}
                  disabled={applyingProposal}
                  className="gap-1.5"
                >
                  <XCircle className="h-4 w-4" />
                  Discard Proposal
                </Button>
                <Button
                  data-testid="approve-skill-proposal-btn"
                  size="sm"
                  onClick={handleApproveProposal}
                  disabled={applyingProposal || !proposalDraft.trim()}
                  className="gap-1.5"
                >
                  <CheckCircle2 className="h-4 w-4" />
                  {applyingProposal
                    ? "Applying..."
                    : `Approve & Apply Skill v${nextVersionNumber}`}
                </Button>
              </div>
            </div>
          )}
        </CardContent>
      </Card>

      {/* Recent Human Critiques & Skill History Revert */}
      <Card className={BENTO_CARD}>
        <CardHeader className="pb-3 flex flex-wrap flex-row items-center justify-between gap-3 space-y-0">
          <div>
            <CardTitle className="text-base font-semibold flex items-center gap-2">
              <MessageSquareText className="h-4 w-4 text-amber-400" />
              Recent Human Critiques &amp; Skill History
            </CardTitle>
            <p className="text-xs text-muted-foreground mt-0.5">
              Written feedback from Review powers both live weight scaling and 4-agent revisions.
            </p>
          </div>
          <Button
            variant="outline"
            size="sm"
            onClick={handleRevertSkill}
            disabled={
              revertingSkill ||
              !revisionTargetSkill ||
              revisionTargetSkill.history_count === 0
            }
            className="gap-1.5"
          >
            <RotateCcw className="h-3.5 w-3.5" />
            {revertingSkill ? "Reverting..." : "Revert Previous Skill Version"}
          </Button>
        </CardHeader>

        <CardContent className="space-y-3">
          {revisionTargetSkill && (
            <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
              <History className="h-3.5 w-3.5" />
              <span>
                Active skill:{" "}
                <span className="text-foreground font-medium">
                  {revisionTargetSkill.game_name} v{revisionTargetSkill.version}
                </span>
              </span>
              <span>·</span>
              <span>{revisionTargetSkill.history_count} saved rollback snapshots</span>
              <span>·</span>
              <span>
                {revisionTargetSkill.feedback_since_evolution} new critiques since last evolution
              </span>
            </div>
          )}

          <Separator className="opacity-50" />

          {recentCritiques.length > 0 ? (
            <div className="space-y-2">
              {recentCritiques.map((item, idx) => {
                const isApprove =
                  item.action === "approve" || item.action === "favorite";
                const score = item.score ?? item.composite_score;
                return (
                  <div
                    key={item.id ?? `${item.clip_id ?? "crit"}-${idx}`}
                    className="rounded-lg border border-border/60 bg-background/60 p-3 flex flex-col sm:flex-row sm:items-start justify-between gap-2"
                  >
                    <div className="space-y-1 min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <Badge
                          variant={isApprove ? "default" : "destructive"}
                          className="text-[10px] gap-1"
                        >
                          {isApprove ? (
                            <ThumbsUp className="h-2.5 w-2.5" />
                          ) : (
                            <ThumbsDown className="h-2.5 w-2.5" />
                          )}
                          {item.action}
                        </Badge>
                        <span className="text-xs font-medium truncate">
                          {item.title || "Untitled Clip"}
                        </span>
                        {typeof score === "number" && (
                          <span className="text-[11px] text-muted-foreground tabular-nums">
                            Score {Math.round(score)}
                          </span>
                        )}
                        {item.rationale_agreed !== null &&
                          item.rationale_agreed !== undefined && (
                            <Badge variant="outline" className="text-[10px] gap-1">
                              <Sparkles className="h-2.5 w-2.5" />
                              {item.rationale_agreed ? "Agreed" : "Disagreed"}
                            </Badge>
                          )}
                      </div>
                      <p className="text-xs text-muted-foreground">
                        {item.written_reason?.trim()
                          ? `"${item.written_reason}"`
                          : "No written note provided."}
                      </p>
                    </div>
                    {item.game_id && (
                      <Badge variant="secondary" className="text-[10px] shrink-0">
                        {formatGameLabel(item.game_id)}
                      </Badge>
                    )}
                  </div>
                );
              })}
            </div>
          ) : (
            <p className="text-xs text-muted-foreground py-4 text-center">
              No human critiques recorded yet. Add written reasons while approving or rejecting clips in Review.
            </p>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
