import { useState, useEffect, useCallback, useMemo } from "react";
import { invoke } from "@tauri-apps/api/core";
import {
  Activity,
  AlertTriangle,
  Brain,
  CheckCircle2,
  Cpu,
  FileDiff,
  History,
  MessageSquareText,
  Play,
  Radar,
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
import {
  runVodBenchmark,
  runVodOptimize,
  type VodBenchmarkResult,
  type VodOptimizeProposal,
} from "@/lib/tauri";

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

interface SkillHistoryVersion {
  version: number;
  content: string;
  updated_at?: string | null;
  saved_at?: string | null;
  changes_summary?: string | null;
}

interface EvalMetricSnapshot {
  oof_roc_auc?: number | null;
  roc_auc?: number | null;
  pr_auc?: number | null;
  brier_score?: number | null;
  brier?: number | null;
  score_separation?: number | null;
  separation?: number | null;
}

interface OfflineEvalReport {
  game_id?: string | null;
  n_clips?: number;
  total_clips?: number;
  baseline?: EvalMetricSnapshot;
  calibrated?: EvalMetricSnapshot;
  ranker?: EvalMetricSnapshot;
  go_no_go?: string | boolean;
  gate_status?: string;
  gate_passed?: boolean;
  passed?: boolean;
  gate_reasons?: string[];
  reasons?: string[];
  summary?: string;
}

interface SideBySideDiffRow {
  leftLine: string | null;
  leftType: "same" | "remove" | "empty";
  rightLine: string | null;
  rightType: "same" | "add" | "empty";
}

function normalizeSkillHistory(raw: unknown): SkillHistoryVersion[] {
  if (!Array.isArray(raw)) return [];
  const entries: SkillHistoryVersion[] = [];
  for (const item of raw) {
    if (!item || typeof item !== "object") continue;
    const rec = item as Record<string, unknown>;
    const version = Number(rec.version);
    if (!Number.isFinite(version) || version <= 0) continue;
    entries.push({
      version,
      content: typeof rec.content === "string" ? rec.content : String(rec.markdown ?? ""),
      updated_at: typeof rec.updated_at === "string" ? rec.updated_at : null,
      saved_at: typeof rec.saved_at === "string" ? rec.saved_at : null,
      changes_summary: typeof rec.changes_summary === "string" ? rec.changes_summary : null,
    });
  }
  return entries.sort((a, b) => a.version - b.version);
}

function computeSideBySideDiff(beforeText: string, afterText: string): {
  rows: SideBySideDiffRow[];
  addedCount: number;
  removedCount: number;
} {
  const a = beforeText.replace(/\r\n/g, "\n").split("\n");
  const b = afterText.replace(/\r\n/g, "\n").split("\n");
  const maxLines = 400;
  const aSlice = a.slice(0, maxLines);
  const bSlice = b.slice(0, maxLines);
  const m = aSlice.length;
  const n = bSlice.length;

  // LCS DP table for line-level diff
  const dp: Uint16Array[] = Array.from({ length: m + 1 }, () => new Uint16Array(n + 1));
  for (let i = m - 1; i >= 0; i--) {
    for (let j = n - 1; j >= 0; j--) {
      if (aSlice[i] === bSlice[j]) {
        dp[i][j] = dp[i + 1][j + 1] + 1;
      } else {
        dp[i][j] = dp[i + 1][j] >= dp[i][j + 1] ? dp[i + 1][j] : dp[i][j + 1];
      }
    }
  }

  const rows: SideBySideDiffRow[] = [];
  let addedCount = 0;
  let removedCount = 0;
  let i = 0;
  let j = 0;

  while (i < m || j < n) {
    if (i < m && j < n && aSlice[i] === bSlice[j]) {
      rows.push({
        leftLine: aSlice[i],
        leftType: "same",
        rightLine: bSlice[j],
        rightType: "same",
      });
      i++;
      j++;
    } else {
      const removedBatch: string[] = [];
      const addedBatch: string[] = [];
      while (i < m && (j >= n || (aSlice[i] !== bSlice[j] && dp[i + 1][j] >= dp[i][j + 1]))) {
        removedBatch.push(aSlice[i]);
        i++;
      }
      while (j < n && (i >= m || (aSlice[i] !== bSlice[j] && dp[i][j + 1] > dp[i + 1][j]))) {
        addedBatch.push(bSlice[j]);
        j++;
      }
      const span = Math.max(removedBatch.length, addedBatch.length);
      for (let k = 0; k < span; k++) {
        const left = k < removedBatch.length ? removedBatch[k] : null;
        const right = k < addedBatch.length ? addedBatch[k] : null;
        if (left !== null) removedCount++;
        if (right !== null) addedCount++;
        rows.push({
          leftLine: left,
          leftType: left !== null ? "remove" : "empty",
          rightLine: right,
          rightType: right !== null ? "add" : "empty",
        });
      }
    }
  }

  return { rows, addedCount, removedCount };
}

function formatMetric(val: number | null | undefined, digits = 3, suffix = ""): string {
  if (typeof val !== "number" || !Number.isFinite(val)) return "—";
  return `${val.toFixed(digits)}${suffix}`;
}

function formatRatioPct(val: number | null | undefined): string {
  if (typeof val !== "number" || !Number.isFinite(val)) return "—";
  const pct = val <= 1 && val >= 0 ? val * 100 : val;
  return `${pct.toFixed(1)}%`;
}

function defaultCreatorHandlesForGame(gameId: string): string {
  switch (gameId.toLowerCase()) {
    case "league":
      return "caedrel, doublelift";
    case "pubg":
      return "tgltn";
    default:
      return "caedrel, doublelift, tgltn";
  }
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

  const [skillHistory, setSkillHistory] = useState<SkillHistoryVersion[]>([]);
  const [diffBaseVersion, setDiffBaseVersion] = useState<number | null>(null);
  const [diffCompareVersion, setDiffCompareVersion] = useState<number | null>(null);
  const [runningBacktest, setRunningBacktest] = useState<boolean>(false);
  const [offlineEval, setOfflineEval] = useState<OfflineEvalReport | null>(null);

  const [vodCreatorHandles, setVodCreatorHandles] = useState<string>(() =>
    defaultCreatorHandlesForGame("")
  );
  const [vodHandlesTouched, setVodHandlesTouched] = useState<boolean>(false);
  const [runningVodBenchmark, setRunningVodBenchmark] = useState<boolean>(false);
  const [vodBenchmark, setVodBenchmark] = useState<VodBenchmarkResult | null>(null);
  const [runningVodOptimize, setRunningVodOptimize] = useState<boolean>(false);
  const [vodProposal, setVodProposal] = useState<VodOptimizeProposal | null>(null);
  const [vodProposalDraft, setVodProposalDraft] = useState<string>("");
  const [applyingVodProposal, setApplyingVodProposal] = useState<boolean>(false);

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
    if (!vodHandlesTouched) {
      setVodCreatorHandles(defaultCreatorHandlesForGame(selectedGame));
    }
  }, [selectedGame, loadDashboard, vodHandlesTouched]);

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

  useEffect(() => {
    let active = true;
    if (!revisionTargetGameId) {
      setSkillHistory([]);
      return;
    }
    invoke<unknown>("get_game_skill_history", { gameId: revisionTargetGameId })
      .then((res) => {
        if (!active) return;
        setSkillHistory(normalizeSkillHistory(res));
      })
      .catch(() => {
        if (!active) return;
        setSkillHistory([]);
      });
    return () => {
      active = false;
    };
  }, [revisionTargetGameId, revisionTargetSkill?.version, revisionTargetSkill?.history_count]);

  const timelineVersions = useMemo<SkillHistoryVersion[]>(() => {
    const byVersion = new Map<number, SkillHistoryVersion>();
    for (const entry of skillHistory) {
      byVersion.set(entry.version, entry);
    }
    if (revisionTargetSkill && !byVersion.has(revisionTargetSkill.version)) {
      byVersion.set(revisionTargetSkill.version, {
        version: revisionTargetSkill.version,
        content: revisionTargetSkill.content,
        updated_at: revisionTargetSkill.updated_at,
      });
    }
    return Array.from(byVersion.values()).sort((a, b) => a.version - b.version);
  }, [skillHistory, revisionTargetSkill]);

  useEffect(() => {
    if (timelineVersions.length >= 2) {
      const latest = timelineVersions[timelineVersions.length - 1].version;
      const previous = timelineVersions[timelineVersions.length - 2].version;
      setDiffBaseVersion((prev) =>
        prev !== null && timelineVersions.some((v) => v.version === prev) ? prev : previous
      );
      setDiffCompareVersion((prev) =>
        prev !== null && timelineVersions.some((v) => v.version === prev) ? prev : latest
      );
    } else if (timelineVersions.length === 1) {
      const only = timelineVersions[0].version;
      setDiffBaseVersion(only);
      setDiffCompareVersion(only);
    } else {
      setDiffBaseVersion(null);
      setDiffCompareVersion(null);
    }
  }, [timelineVersions]);

  const selectedBaseEntry = useMemo(
    () => timelineVersions.find((v) => v.version === diffBaseVersion) ?? null,
    [timelineVersions, diffBaseVersion]
  );
  const selectedCompareEntry = useMemo(
    () => timelineVersions.find((v) => v.version === diffCompareVersion) ?? null,
    [timelineVersions, diffCompareVersion]
  );

  const versionDiff = useMemo(() => {
    if (!selectedBaseEntry || !selectedCompareEntry) {
      return { rows: [] as SideBySideDiffRow[], addedCount: 0, removedCount: 0 };
    }
    return computeSideBySideDiff(selectedBaseEntry.content, selectedCompareEntry.content);
  }, [selectedBaseEntry, selectedCompareEntry]);

  const handleRunOfflineBacktest = async () => {
    if (runningBacktest) return;
    setRunningBacktest(true);
    try {
      const res = await invoke<OfflineEvalReport>("run_offline_eval_harness", {
        gameId: selectedGame || null,
      });
      setOfflineEval(res);
      toast.success("Offline backtest benchmark complete");
    } catch (e) {
      toast.error(`Offline backtest failed: ${e}`);
    } finally {
      setRunningBacktest(false);
    }
  };

  const handleRunVodBenchmark = async () => {
    if (runningVodBenchmark) return;
    setRunningVodBenchmark(true);
    try {
      const handles = vodCreatorHandles
        .split(",")
        .map((h) => h.trim().replace(/^@+/, ""))
        .filter(Boolean);
      const res = await runVodBenchmark(
        selectedGame || undefined,
        handles.length > 0 ? handles : undefined
      );
      setVodBenchmark(res);
      toast.success("Creator VOD benchmark complete");
    } catch (e) {
      toast.error(`VOD benchmark failed: ${e}`);
    } finally {
      setRunningVodBenchmark(false);
    }
  };

  const handleProposeVodSkillUpdate = async () => {
    if (runningVodOptimize) return;
    setRunningVodOptimize(true);
    try {
      const res = await runVodOptimize(revisionTargetGameId);
      setVodProposal(res);
      const md = res.proposed_markdown ?? res.proposed_content ?? res.content ?? "";
      setVodProposalDraft(md);
      toast.success(
        `VOD Skill update proposal ready for ${formatGameLabel(revisionTargetGameId)} — review before applying`
      );
    } catch (e) {
      toast.error(`VOD skill proposal failed: ${e}`);
    } finally {
      setRunningVodOptimize(false);
    }
  };

  const handleApproveVodProposal = async () => {
    if (!vodProposal || applyingVodProposal) return;
    setApplyingVodProposal(true);
    try {
      const targetId = vodProposal.game_id || revisionTargetGameId;
      await invoke("apply_agentic_skill_proposal", {
        gameId: targetId,
        proposedMarkdown: vodProposalDraft,
      });
      toast.success(`Applied VOD-calibrated skill update for ${formatGameLabel(targetId)}`);
      setVodProposal(null);
      setVodProposalDraft("");
      await Promise.all([loadMetadata(), loadDashboard(selectedGame)]);
    } catch (e) {
      toast.error(`Failed to apply VOD skill update: ${e}`);
    } finally {
      setApplyingVodProposal(false);
    }
  };

  const handleDiscardVodProposal = () => {
    setVodProposal(null);
    setVodProposalDraft("");
    toast.info("VOD skill proposal discarded — active skill unchanged");
  };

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

      {/* Offline Backtest Benchmark Card */}
      <Card data-testid="offline-backtest-card" className={BENTO_CARD}>
        <CardHeader className="pb-3 flex flex-wrap flex-row items-center justify-between gap-3 space-y-0">
          <div>
            <CardTitle className="text-base font-semibold flex items-center gap-2">
              <Scale className="h-4 w-4 text-emerald-400" />
              Offline Backtest Benchmark
              <Badge variant="outline" className="text-[11px]">
                {selectedGame ? formatGameLabel(selectedGame) : "All Games"}
              </Badge>
            </CardTitle>
            <p className="text-xs text-muted-foreground mt-0.5">
              Compares the frozen baseline against the calibrated ranker with grouped CV metrics and Go/No-Go gate status.
            </p>
          </div>
          <Button
            data-testid="run-offline-backtest-btn"
            variant="outline"
            size="sm"
            onClick={handleRunOfflineBacktest}
            disabled={runningBacktest}
            className="gap-2"
          >
            {runningBacktest ? (
              <RefreshCw className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Play className="h-3.5 w-3.5" />
            )}
            {runningBacktest ? "Running Backtest..." : "Run Offline Backtest"}
          </Button>
        </CardHeader>
        <CardContent className="space-y-3">
          {offlineEval ? (
            (() => {
              const baseline = offlineEval.baseline ?? {};
              const calibrated = offlineEval.calibrated ?? offlineEval.ranker ?? {};
              const rawGate =
                offlineEval.gate_status ??
                (typeof offlineEval.go_no_go === "string" ? offlineEval.go_no_go : undefined);
              const isPass =
                rawGate !== undefined
                  ? rawGate.toUpperCase() === "PASS" || rawGate.toUpperCase() === "GO"
                  : Boolean(offlineEval.gate_passed ?? offlineEval.passed ?? offlineEval.go_no_go === true);
              const gateLabel = isPass ? "PASS" : "HOLD";
              const gateReasons = offlineEval.gate_reasons ?? offlineEval.reasons ?? [];
              const clipCount = offlineEval.n_clips ?? offlineEval.total_clips;
              const rows = [
                {
                  label: "OOF ROC-AUC",
                  base: baseline.oof_roc_auc ?? baseline.roc_auc,
                  cal: calibrated.oof_roc_auc ?? calibrated.roc_auc,
                  digits: 3,
                },
                {
                  label: "PR-AUC",
                  base: baseline.pr_auc,
                  cal: calibrated.pr_auc,
                  digits: 3,
                },
                {
                  label: "Brier Score",
                  base: baseline.brier_score ?? baseline.brier,
                  cal: calibrated.brier_score ?? calibrated.brier,
                  digits: 3,
                  lowerIsBetter: true,
                },
                {
                  label: "Score Separation",
                  base: baseline.score_separation ?? baseline.separation,
                  cal: calibrated.score_separation ?? calibrated.separation,
                  digits: 1,
                },
              ];

              return (
                <div className="space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2 text-xs text-muted-foreground">
                      <span>Go/No-Go Gate:</span>
                      <Badge
                        variant="outline"
                        className={`text-[11px] font-semibold ${
                          isPass
                            ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                            : "border-amber-500/40 bg-amber-500/15 text-amber-300"
                        }`}
                      >
                        {gateLabel}
                      </Badge>
                      {typeof clipCount === "number" && (
                        <span className="tabular-nums">· {clipCount} labeled clips evaluated</span>
                      )}
                    </div>
                  </div>
                  <div className="grid grid-cols-2 lg:grid-cols-4 gap-2.5">
                    {rows.map((row) => {
                      const delta =
                        typeof row.base === "number" && typeof row.cal === "number"
                          ? row.cal - row.base
                          : null;
                      const improved =
                        delta !== null &&
                        (row.lowerIsBetter ? delta <= 0 : delta >= 0);
                      return (
                        <div
                          key={row.label}
                          className="rounded-lg border border-border/60 bg-background/60 p-3 space-y-1"
                        >
                          <p className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
                            {row.label}
                          </p>
                          <div className="flex items-baseline justify-between gap-2 tabular-nums">
                            <span className="text-xs text-muted-foreground">
                              Base: {formatMetric(row.base, row.digits)}
                            </span>
                            <span className="text-sm font-bold text-foreground">
                              {formatMetric(row.cal, row.digits)}
                            </span>
                          </div>
                          {delta !== null && (
                            <p
                              className={`text-[11px] font-mono tabular-nums ${
                                improved ? "text-emerald-400" : "text-rose-400"
                              }`}
                            >
                              {delta >= 0 ? "+" : ""}
                              {delta.toFixed(row.digits)} vs baseline
                            </p>
                          )}
                        </div>
                      );
                    })}
                  </div>
                  {offlineEval.summary && (
                    <p className="text-xs text-muted-foreground">{offlineEval.summary}</p>
                  )}
                  {gateReasons.length > 0 && (
                    <ul className="space-y-0.5 text-[11px] text-muted-foreground list-disc pl-4">
                      {gateReasons.map((reason, idx) => (
                        <li key={idx}>{reason}</li>
                      ))}
                    </ul>
                  )}
                </div>
              );
            })()
          ) : (
            <p className="text-xs text-muted-foreground">
              Click &ldquo;Run Offline Backtest&rdquo; to evaluate Baseline vs. Calibrated Ranker OOF ROC-AUC, PR-AUC, Brier Score, and Score Separation.
            </p>
          )}
        </CardContent>
      </Card>

      {/* Creator VOD Benchmark & Multi-Format Forensics */}
      <Card data-testid="vod-benchmark-card" className={BENTO_CARD}>
        <CardHeader className="pb-3 flex flex-wrap flex-row items-center justify-between gap-3 space-y-0">
          <div>
            <CardTitle className="text-base font-semibold flex items-center gap-2">
              <Radar className="h-4 w-4 text-violet-400" />
              Creator VOD Benchmark &amp; Multi-Format Forensics
              <Badge variant="outline" className="text-[11px]">
                {selectedGame ? formatGameLabel(selectedGame) : "All Games"}
              </Badge>
            </CardTitle>
            <p className="text-xs text-muted-foreground mt-0.5">
              Benchmarks highlight localization (tIoU@0.2, tIoU@0.3, #1 Peak hit rate) against top creator VODs and isolates missed vs. false-positive signals.
            </p>
          </div>
          <div className="flex items-center gap-2 flex-wrap">
            <Button
              data-testid="run-vod-benchmark-btn"
              variant="outline"
              size="sm"
              onClick={handleRunVodBenchmark}
              disabled={runningVodBenchmark}
              className="gap-1.5"
            >
              {runningVodBenchmark ? (
                <RefreshCw className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Play className="h-3.5 w-3.5" />
              )}
              {runningVodBenchmark ? "Running Benchmark..." : "Run VOD Benchmark"}
            </Button>
            <Button
              data-testid="propose-vod-skill-update-btn"
              size="sm"
              onClick={handleProposeVodSkillUpdate}
              disabled={runningVodOptimize}
              className="gap-1.5"
            >
              {runningVodOptimize ? (
                <RefreshCw className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Sparkles className="h-3.5 w-3.5" />
              )}
              {runningVodOptimize ? "Proposing Update..." : "Propose Skill Update"}
            </Button>
          </div>
        </CardHeader>

        <CardContent className="space-y-4">
          <div className="flex flex-col sm:flex-row sm:items-center gap-2">
            <label
              htmlFor="vod-creator-handles"
              className="text-xs font-medium text-muted-foreground shrink-0"
            >
              Creator Handles:
            </label>
            <input
              id="vod-creator-handles"
              type="text"
              data-testid="vod-creator-handles-input"
              aria-label="Creator Handles"
              value={vodCreatorHandles}
              onChange={(e) => {
                setVodCreatorHandles(e.target.value);
                setVodHandlesTouched(true);
              }}
              placeholder="caedrel, doublelift, tgltn"
              className="flex-1 h-8 rounded-md border border-border bg-background px-2.5 text-xs text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
            />
            {vodHandlesTouched && (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="h-7 px-2 text-[11px]"
                onClick={() => {
                  setVodHandlesTouched(false);
                  setVodCreatorHandles(defaultCreatorHandlesForGame(selectedGame));
                }}
              >
                Reset Default
              </Button>
            )}
          </div>

          {vodBenchmark ? (
            (() => {
              const overallTiou02 = vodBenchmark.overall?.tiou_02 ?? vodBenchmark.tiou_02;
              const overallTiou03 = vodBenchmark.overall?.tiou_03 ?? vodBenchmark.tiou_03;
              const overallPeak1 =
                vodBenchmark.overall?.top1_peak_hit_rate ??
                vodBenchmark.overall?.peak1_hit_rate ??
                vodBenchmark.top1_peak_hit_rate ??
                vodBenchmark.peak1_hit_rate;
              const formatRows =
                vodBenchmark.by_format ?? vodBenchmark.by_game ?? vodBenchmark.results ?? [];
              const missedSignals =
                vodBenchmark.forensics?.missed_signals ?? vodBenchmark.missed_signals ?? [];
              const falsePositives =
                vodBenchmark.forensics?.false_positives ?? vodBenchmark.false_positives ?? [];
              const forensicsSummary = vodBenchmark.forensics?.summary ?? vodBenchmark.summary;

              return (
                <div data-testid="vod-benchmark-results" className="space-y-4">
                  {/* Overall KPI Strip */}
                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
                    <div className="rounded-lg border border-border/60 bg-background/60 p-3">
                      <p className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
                        tIoU@0.2
                      </p>
                      <p className="mt-1 text-xl font-bold tabular-nums text-cyan-300">
                        {formatRatioPct(overallTiou02)}
                      </p>
                    </div>
                    <div className="rounded-lg border border-border/60 bg-background/60 p-3">
                      <p className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
                        tIoU@0.3
                      </p>
                      <p className="mt-1 text-xl font-bold tabular-nums text-violet-300">
                        {formatRatioPct(overallTiou03)}
                      </p>
                    </div>
                    <div className="rounded-lg border border-border/60 bg-background/60 p-3">
                      <p className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
                        #1 Peak Hit Rate
                      </p>
                      <p className="mt-1 text-xl font-bold tabular-nums text-emerald-400">
                        {formatRatioPct(overallPeak1)}
                      </p>
                    </div>
                  </div>

                  {/* Per-Format / Per-Game Table */}
                  {formatRows.length > 0 && (
                    <div className="rounded-lg border border-border/60 overflow-hidden">
                      <table className="w-full text-xs">
                        <thead className="bg-muted/40">
                          <tr>
                            <th className="text-left px-3 py-2 font-medium text-muted-foreground">Format / Game</th>
                            <th className="text-right px-3 py-2 font-medium text-muted-foreground">tIoU@0.2</th>
                            <th className="text-right px-3 py-2 font-medium text-muted-foreground">tIoU@0.3</th>
                            <th className="text-right px-3 py-2 font-medium text-muted-foreground">#1 Peak</th>
                            <th className="text-right px-3 py-2 font-medium text-muted-foreground">Samples</th>
                          </tr>
                        </thead>
                        <tbody>
                          {formatRows.map((row, idx) => (
                            <tr key={`${row.format ?? row.game_id ?? "row"}-${idx}`} className="border-t border-border/40">
                              <td className="px-3 py-2 font-medium">
                                {[row.format, row.game_id ? formatGameLabel(row.game_id) : null, row.creator_handle ? `@${row.creator_handle}` : null]
                                  .filter(Boolean)
                                  .join(" · ") || `Bucket ${idx + 1}`}
                              </td>
                              <td className="px-3 py-2 text-right tabular-nums text-cyan-300">
                                {formatRatioPct(row.tiou_02)}
                              </td>
                              <td className="px-3 py-2 text-right tabular-nums text-violet-300">
                                {formatRatioPct(row.tiou_03)}
                              </td>
                              <td className="px-3 py-2 text-right tabular-nums text-emerald-400">
                                {formatRatioPct(row.top1_peak_hit_rate ?? row.peak1_hit_rate)}
                              </td>
                              <td className="px-3 py-2 text-right tabular-nums text-muted-foreground">
                                {row.sample_count ?? "—"}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}

                  {/* Missed vs False-Positive Signal Forensics */}
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                    <div className="rounded-lg border border-amber-500/30 bg-amber-500/5 p-3 space-y-2">
                      <div className="flex items-center justify-between">
                        <span className="text-xs font-semibold text-amber-300 flex items-center gap-1.5">
                          <AlertTriangle className="h-3.5 w-3.5" />
                          Missed Peak Signals ({missedSignals.length})
                        </span>
                      </div>
                      {missedSignals.length > 0 ? (
                        <ul className="space-y-1.5 text-[11px]">
                          {missedSignals.map((item, idx) => (
                            <li key={idx} className="rounded bg-background/60 px-2 py-1.5 border border-border/50">
                              <div className="flex items-center justify-between gap-2">
                                <span className="font-mono font-medium text-foreground">
                                  {item.signal ?? item.label ?? "unknown_signal"}
                                </span>
                                {typeof item.count === "number" && (
                                  <Badge variant="outline" className="text-[10px] tabular-nums">
                                    ×{item.count}
                                  </Badge>
                                )}
                              </div>
                              {item.reason && (
                                <p className="text-muted-foreground mt-0.5">{item.reason}</p>
                              )}
                            </li>
                          ))}
                        </ul>
                      ) : (
                        <p className="text-[11px] text-muted-foreground">No missed signals reported.</p>
                      )}
                    </div>

                    <div className="rounded-lg border border-rose-500/30 bg-rose-500/5 p-3 space-y-2">
                      <div className="flex items-center justify-between">
                        <span className="text-xs font-semibold text-rose-300 flex items-center gap-1.5">
                          <XCircle className="h-3.5 w-3.5" />
                          False-Positive Triggers ({falsePositives.length})
                        </span>
                      </div>
                      {falsePositives.length > 0 ? (
                        <ul className="space-y-1.5 text-[11px]">
                          {falsePositives.map((item, idx) => (
                            <li key={idx} className="rounded bg-background/60 px-2 py-1.5 border border-border/50">
                              <div className="flex items-center justify-between gap-2">
                                <span className="font-mono font-medium text-foreground">
                                  {item.signal ?? item.label ?? "unknown_trigger"}
                                </span>
                                {typeof item.count === "number" && (
                                  <Badge variant="outline" className="text-[10px] tabular-nums">
                                    ×{item.count}
                                  </Badge>
                                )}
                              </div>
                              {item.reason && (
                                <p className="text-muted-foreground mt-0.5">{item.reason}</p>
                              )}
                            </li>
                          ))}
                        </ul>
                      ) : (
                        <p className="text-[11px] text-muted-foreground">No false-positive triggers reported.</p>
                      )}
                    </div>
                  </div>

                  {forensicsSummary && (
                    <p className="text-xs text-muted-foreground">{forensicsSummary}</p>
                  )}
                </div>
              );
            })()
          ) : (
            <p className="text-xs text-muted-foreground">
              Click &ldquo;Run VOD Benchmark&rdquo; to evaluate creator VOD peak localization and signal forensics across formats.
            </p>
          )}

          {/* VOD Skill Update Diff Preview & Human Approval Gate */}
          {vodProposal && (
            <div
              data-testid="vod-skill-proposal-gate"
              className="space-y-3 rounded-xl border border-violet-500/40 bg-background/70 p-4"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <FileDiff className="h-4 w-4 text-violet-400" />
                  <h3 className="text-sm font-semibold">
                    VOD-Calibrated Skill Proposal ({formatGameLabel(vodProposal.game_id || revisionTargetGameId)})
                  </h3>
                </div>
                <Badge
                  variant="outline"
                  className="border-amber-500/40 bg-amber-500/10 text-amber-300 text-[11px]"
                >
                  Human Approval Gate — Review Diff Before Applying
                </Badge>
              </div>

              {(vodProposal.changes_summary || vodProposal.summary || vodProposal.rationale) && (
                <p className="text-xs text-muted-foreground">
                  {vodProposal.changes_summary ?? vodProposal.summary ?? vodProposal.rationale}
                </p>
              )}

              {vodProposal.metrics_delta && (
                <div className="flex flex-wrap gap-2 text-[11px] tabular-nums">
                  {typeof vodProposal.metrics_delta.tiou_02_after === "number" && (
                    <Badge variant="secondary">
                      tIoU@0.2: {formatRatioPct(vodProposal.metrics_delta.tiou_02_before)} →{" "}
                      {formatRatioPct(vodProposal.metrics_delta.tiou_02_after)}
                    </Badge>
                  )}
                  {typeof vodProposal.metrics_delta.tiou_03_after === "number" && (
                    <Badge variant="secondary">
                      tIoU@0.3: {formatRatioPct(vodProposal.metrics_delta.tiou_03_before)} →{" "}
                      {formatRatioPct(vodProposal.metrics_delta.tiou_03_after)}
                    </Badge>
                  )}
                  {typeof vodProposal.metrics_delta.top1_peak_after === "number" && (
                    <Badge variant="secondary">
                      #1 Peak: {formatRatioPct(vodProposal.metrics_delta.top1_peak_before)} →{" "}
                      {formatRatioPct(vodProposal.metrics_delta.top1_peak_after)}
                    </Badge>
                  )}
                </div>
              )}

              {vodProposal.diff_preview && (
                <pre className="rounded-lg border border-border/60 bg-card/80 p-3 text-[11px] font-mono overflow-x-auto whitespace-pre-wrap text-foreground/90">
                  {vodProposal.diff_preview}
                </pre>
              )}

              <div className="space-y-1.5">
                <label
                  htmlFor="vod-proposed-skill-markdown"
                  className="text-xs font-medium text-muted-foreground"
                >
                  Proposed Skill Markdown (editable before applying)
                </label>
                <textarea
                  id="vod-proposed-skill-markdown"
                  data-testid="vod-proposal-markdown"
                  value={vodProposalDraft}
                  onChange={(e) => setVodProposalDraft(e.target.value)}
                  rows={8}
                  className="w-full rounded-lg border border-border bg-background px-3 py-2 font-mono text-xs text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
                />
              </div>

              <div className="flex flex-wrap items-center justify-end gap-2">
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  data-testid="discard-vod-proposal-btn"
                  disabled={applyingVodProposal}
                  onClick={handleDiscardVodProposal}
                  className="gap-1.5"
                >
                  <XCircle className="h-3.5 w-3.5" />
                  Discard
                </Button>
                <Button
                  type="button"
                  size="sm"
                  data-testid="approve-vod-proposal-btn"
                  disabled={applyingVodProposal || !vodProposalDraft.trim()}
                  onClick={handleApproveVodProposal}
                  className="gap-1.5"
                >
                  <CheckCircle2 className="h-3.5 w-3.5" />
                  {applyingVodProposal ? "Applying..." : "Approve & Apply VOD Skill Update"}
                </Button>
              </div>
            </div>
          )}
        </CardContent>
      </Card>

      {/* Historical Skill Version Diff Timeline */}
      <Card data-testid="skill-version-timeline" className={BENTO_CARD}>
        <CardHeader className="pb-3 flex flex-wrap flex-row items-center justify-between gap-3 space-y-0">
          <div>
            <CardTitle className="text-base font-semibold flex items-center gap-2">
              <FileDiff className="h-4 w-4 text-cyan-400" />
              Skill Version Timeline
              <Badge variant="outline" className="text-[11px]">
                {formatGameLabel(revisionTargetGameId)}
              </Badge>
            </CardTitle>
            <p className="text-xs text-muted-foreground mt-0.5">
              Compare any two saved versions side-by-side to inspect rubric additions and removals.
            </p>
          </div>
          {timelineVersions.length > 0 && (
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <div className="flex items-center gap-1.5">
                <span className="text-muted-foreground">From</span>
                <select
                  aria-label="Base skill version"
                  value={diffBaseVersion ?? ""}
                  onChange={(e) => setDiffBaseVersion(Number(e.target.value))}
                  className="h-7 rounded border border-border bg-background px-2 text-xs text-foreground"
                >
                  {timelineVersions.map((entry) => (
                    <option key={`base-${entry.version}`} value={entry.version}>
                      v{entry.version}
                    </option>
                  ))}
                </select>
              </div>
              <span className="text-muted-foreground">→</span>
              <div className="flex items-center gap-1.5">
                <span className="text-muted-foreground">To</span>
                <select
                  aria-label="Compare skill version"
                  value={diffCompareVersion ?? ""}
                  onChange={(e) => setDiffCompareVersion(Number(e.target.value))}
                  className="h-7 rounded border border-border bg-background px-2 text-xs text-foreground"
                >
                  {timelineVersions.map((entry) => (
                    <option key={`cmp-${entry.version}`} value={entry.version}>
                      v{entry.version}
                    </option>
                  ))}
                </select>
              </div>
              <Badge
                variant="outline"
                className="border-emerald-500/40 bg-emerald-500/10 text-emerald-300 text-[10px] tabular-nums"
              >
                +{versionDiff.addedCount}
              </Badge>
              <Badge
                variant="outline"
                className="border-rose-500/40 bg-rose-500/10 text-rose-300 text-[10px] tabular-nums"
              >
                -{versionDiff.removedCount}
              </Badge>
            </div>
          )}
        </CardHeader>
        <CardContent className="space-y-3">
          {timelineVersions.length > 0 && (
            <div className="flex items-center gap-1.5 flex-wrap text-[11px]">
              {timelineVersions.map((entry, idx) => {
                const isBase = entry.version === diffBaseVersion;
                const isCompare = entry.version === diffCompareVersion;
                return (
                  <div key={entry.version} className="flex items-center gap-1.5">
                    {idx > 0 && <span className="text-muted-foreground">→</span>}
                    <button
                      type="button"
                      onClick={() => {
                        if (diffCompareVersion !== null && entry.version < diffCompareVersion) {
                          setDiffBaseVersion(entry.version);
                        } else {
                          setDiffCompareVersion(entry.version);
                        }
                      }}
                      className={`rounded-full px-2.5 py-0.5 border text-[11px] transition-colors cursor-pointer ${
                        isCompare
                          ? "border-cyan-500/60 bg-cyan-500/15 text-cyan-200 font-medium"
                          : isBase
                            ? "border-amber-500/50 bg-amber-500/15 text-amber-200 font-medium"
                            : "border-border/70 bg-background/60 text-muted-foreground hover:text-foreground"
                      }`}
                    >
                      v{entry.version}
                    </button>
                  </div>
                );
              })}
            </div>
          )}

          {timelineVersions.length >= 2 && selectedBaseEntry && selectedCompareEntry ? (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-2 font-mono text-[11px]">
              <div className="rounded-lg border border-border/60 bg-background/70 overflow-hidden">
                <div className="px-2.5 py-1.5 border-b border-border/50 bg-muted/30 text-[10px] text-muted-foreground flex justify-between">
                  <span>v{selectedBaseEntry.version} (Base)</span>
                  <span>{selectedBaseEntry.saved_at || selectedBaseEntry.updated_at || ""}</span>
                </div>
                <div className="max-h-64 overflow-auto divide-y divide-border/20">
                  {versionDiff.rows.map((row, idx) => (
                    <div
                      key={`left-${idx}`}
                      className={`px-2.5 py-0.5 whitespace-pre-wrap break-words min-h-[1.25rem] ${
                        row.leftType === "remove"
                          ? "bg-rose-500/15 text-rose-300"
                          : row.leftType === "empty"
                            ? "bg-muted/20 text-muted-foreground/30"
                            : "text-muted-foreground"
                      }`}
                    >
                      {row.leftType === "remove" ? `- ${row.leftLine ?? ""}` : row.leftLine ?? ""}
                    </div>
                  ))}
                </div>
              </div>

              <div className="rounded-lg border border-border/60 bg-background/70 overflow-hidden">
                <div className="px-2.5 py-1.5 border-b border-border/50 bg-muted/30 text-[10px] text-muted-foreground flex justify-between">
                  <span>v{selectedCompareEntry.version} (Compare)</span>
                  <span>{selectedCompareEntry.saved_at || selectedCompareEntry.updated_at || ""}</span>
                </div>
                <div className="max-h-64 overflow-auto divide-y divide-border/20">
                  {versionDiff.rows.map((row, idx) => (
                    <div
                      key={`right-${idx}`}
                      className={`px-2.5 py-0.5 whitespace-pre-wrap break-words min-h-[1.25rem] ${
                        row.rightType === "add"
                          ? "bg-emerald-500/15 text-emerald-300"
                          : row.rightType === "empty"
                            ? "bg-muted/20 text-muted-foreground/30"
                            : "text-muted-foreground"
                      }`}
                    >
                      {row.rightType === "add" ? `+ ${row.rightLine ?? ""}` : row.rightLine ?? ""}
                    </div>
                  ))}
                </div>
              </div>
            </div>
          ) : (
            <p className="text-xs text-muted-foreground">
              {timelineVersions.length === 1
                ? `Only v${timelineVersions[0].version} is saved for ${formatGameLabel(revisionTargetGameId)}. Apply a skill revision to compare version diffs.`
                : `No saved skill history snapshots found yet for ${formatGameLabel(revisionTargetGameId)}.`}
            </p>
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
