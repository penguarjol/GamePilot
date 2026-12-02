import { useState, useEffect, useCallback, useRef, useMemo } from "react";
import { invoke, convertFileSrc } from "@tauri-apps/api/core";
import { useNavigate, useSearchParams } from "react-router-dom";
import { ChevronDown, ChevronRight, RotateCcw, Sparkles, Check, X } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Separator } from "@/components/ui/separator";
import type { Clip } from "@/types";

const BENTO_CARD = "bg-card/90 border-border/70 shadow-sm";

const MOOD_KEYS = ["skill", "funny", "montage", "viral"] as const;
type MoodKey = (typeof MOOD_KEYS)[number];

const CRITIQUE_CHIPS = [
  "Just loud noise",
  "Compilation only",
  "Missed the real play",
  "Wrong moment",
  "Too long / slow",
] as const;

interface GameCalibration {
  game_id: string;
  stats: Record<string, number>;
  signal_weights: {
    audio_scale: number;
    scene_scale: number;
    motion_scale: number;
    reaction_scale: number;
    score_bias: number;
    standalone_bar_shift: number;
  };
  feedback_since_evolution: number;
  evolve_threshold: number;
}

interface GameSkillVersionSummary {
  game_id: string;
  game_name: string;
  version: number;
}

interface PendingGameCount {
  game_id: string;
  count: number;
}

function scoreTone(score: number): string {
  if (score >= 85) return "text-green-400";
  if (score >= 70) return "text-blue-400";
  if (score >= 55) return "text-yellow-400";
  return "text-red-400";
}

function ConfidenceBar({ value, threshold = 0.8, hasRationale = false }: { value: number; threshold?: number; hasRationale?: boolean }) {
  const pct = value * 100;
  const threshPct = threshold * 100;
  return (
    <div className="space-y-1">
      <div className="relative h-3 rounded-full bg-muted overflow-hidden">
        <div
          className={`absolute left-0 top-0 h-full rounded-full ${pct >= threshPct ? "bg-green-500" : "bg-yellow-500"}`}
          style={{ width: `${pct}%` }}
        />
        <div
          className="absolute top-0 h-full w-0.5 bg-muted-foreground/60"
          style={{ left: `${threshPct}%` }}
        />
      </div>
      <div className="flex justify-between text-xs text-muted-foreground">
        <span>{pct.toFixed(0)}% confidence</span>
        <span>{hasRationale ? "Scored by Qwen3" : pct >= threshPct ? "High-signal highlight" : "Needs review"}</span>
      </div>
    </div>
  );
}

function parseMoodScores(raw: Record<string, number> | string | null | undefined): Record<string, number> | null {
  if (!raw) return null;
  if (typeof raw === "string") {
    try { return JSON.parse(raw); } catch { return null; }
  }
  return raw;
}

function formatGameLabel(gameId: string | null | undefined): string {
  if (!gameId) return "Unknown";
  const labels: Record<string, string> = {
    league: "League",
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
    tft: "TFT",
    "arc-raiders": "ARC Raiders",
    "marvel-rivals": "Marvel Rivals",
    generic: "General",
  };
  return labels[gameId.toLowerCase()] ?? gameId;
}

function formatRecBadge(fmt?: string | null, theme?: string | null): { label: string; variant: "default" | "secondary" | "outline" | "destructive" } | null {
  if (!fmt) return null;
  const f = fmt.toLowerCase();
  if (f === "standalone") return { label: "Standalone", variant: "default" };
  if (f === "montage") return { label: theme ? `Montage · ${theme}` : "Montage", variant: "secondary" };
  if (f === "compilation") return { label: theme ? `Compilation · ${theme}` : "Compilation", variant: "secondary" };
  if (f === "skip") return { label: "Weak / Skip", variant: "destructive" };
  return { label: fmt, variant: "outline" };
}

function SignalBar({ label, value }: { label: string; value: number }) {
  return (
    <div className="flex items-center gap-2">
      <span className="text-xs text-muted-foreground w-20 text-right truncate">{label}</span>
      <div className="flex-1 h-2 rounded-full bg-muted overflow-hidden">
        <div className="h-full bg-primary rounded-full" style={{ width: `${Math.min(100, value * 100)}%` }} />
      </div>
      <span className="text-xs w-8 text-right tabular-nums">{(value * 100).toFixed(0)}%</span>
    </div>
  );
}

interface MedalEventEntry {
  event?: string;
  label?: string;
  type?: string;
  name?: string;
  timestamp_ms?: number;
  time_s?: number;
}

interface OcrFlagsObject {
  is_death_screen?: boolean;
  is_non_gameplay?: boolean;
  is_highlight_banner?: boolean;
  highlight_hits?: string[];
  negative_hits?: string[];
}

interface FeatureAttribution {
  feature: string;
  label?: string;
  contribution: number;
}

interface OcrFlagBadge {
  label: string;
  tone: "positive" | "negative" | "neutral";
}

interface ViralFitData {
  viral_fit_score?: number;
  duration_fit?: string;
  benchmark_source?: string;
  reasons?: string[];
}

interface RationaleData {
  what_happened: string;
  why_scored: string;
  mood_fit: Record<string, string>;
  edit_suggestion: string;
  trending_fit: string;
  format_recommendation?: string;
  collection_theme?: string;
  llm_model?: string;
  skill_name?: string;
  llm_prompt?: string;
  llm_raw_output?: string;
  ocr_text?: string | string[] | null;
  ocr_flags?: string[] | OcrFlagsObject | null;
  medal_events?: Array<string | MedalEventEntry> | null;
  feature_attributions?:
    | FeatureAttribution[]
    | { positive?: FeatureAttribution[]; negative?: FeatureAttribution[] }
    | null;
  uncertainty_score?: number | null;
  viral_fit?: ViralFitData | null;
}

interface ClearPendingQueueResult {
  cleared_count?: number;
  cleared?: number;
  queued_videos?: number;
  reprocessed_videos?: number;
  queued_count?: number;
  reprocess_queued?: number;
  videos_queued?: number;
}

interface SuggestedReviewNoteResult {
  suggested_note?: string;
  note?: string;
  draft_note?: string;
  suggested_chips?: string[];
  chips?: string[];
}

function buildLocalFallbackSuggestion(clip: Clip): { note: string; chips: string[] } {
  const rationale = parseRationale(clip.rationale);
  const ocrFlags = extractOcrFlagBadges(rationale?.ocr_flags);
  const hasNegativeOcr = ocrFlags.some(f => f.tone === "negative");
  const durationS = clip.duration_ms ? clip.duration_ms / 1000 : 0;

  const chips: string[] = [];
  if (hasNegativeOcr) chips.push("Dead / spectating screen");
  if (durationS > 0 && durationS < 6) chips.push("Cut off too early");
  if (durationS > 45) chips.push("Too long / slow");
  chips.push("Loud audio, no play");
  chips.push("Funny banter — compilation only");
  chips.push("Dead / spectating screen");
  chips.push("Cut off too early");
  chips.push("Missed the real play");

  const uniqueChips = Array.from(new Set(chips)).slice(0, 6);

  let note = "Low standalone highlight impact — audio or motion spike without a clear payoff play.";
  if (hasNegativeOcr) {
    note = "Clip captures a death, lobby, or spectating screen rather than an active highlight play.";
  } else if (durationS > 0 && durationS < 6) {
    note = "Clip cuts off too early before the highlight play resolves.";
  } else if (clip.transcript && clip.transcript.trim().length > 0) {
    note = "Voice banter or loud reaction triggered detection, but the play itself fits better in a compilation or skip.";
  }

  return { note, chips: uniqueChips };
}

function parseRationale(raw: string | null): RationaleData | null {
  if (!raw) return null;
  try { return JSON.parse(raw); } catch { return null; }
}

function extractOcrFlagBadges(rawFlags: RationaleData["ocr_flags"]): OcrFlagBadge[] {
  if (!rawFlags) return [];
  const badges: OcrFlagBadge[] = [];
  const seen = new Set<string>();
  const pushUnique = (label: string, tone: OcrFlagBadge["tone"]) => {
    const trimmed = label.trim();
    if (!trimmed) return;
    const key = `${tone}:${trimmed.toLowerCase()}`;
    if (seen.has(key)) return;
    seen.add(key);
    badges.push({ label: trimmed, tone });
  };

  if (Array.isArray(rawFlags)) {
    for (const item of rawFlags) {
      const text = String(item ?? "").trim();
      if (!text) continue;
      const lower = text.toLowerCase();
      const tone: OcrFlagBadge["tone"] =
        lower.includes("death") || lower.includes("non_gameplay") || lower.includes("non-gameplay") || lower.includes("lobby")
          ? "negative"
          : lower.includes("highlight") || lower.includes("kill") || lower.includes("victory") || lower.includes("ace")
            ? "positive"
            : "neutral";
      pushUnique(text, tone);
    }
    return badges;
  }

  if (typeof rawFlags === "object") {
    if (rawFlags.is_death_screen) {
      pushUnique("Death Screen Detected", "negative");
    }
    if (rawFlags.is_highlight_banner) {
      pushUnique("Highlight Banner", "positive");
    }
    if (rawFlags.is_non_gameplay) {
      pushUnique("Non-Gameplay", "negative");
    }
    if (Array.isArray(rawFlags.highlight_hits)) {
      for (const hit of rawFlags.highlight_hits) {
        if (typeof hit === "string" && hit.trim()) {
          pushUnique(hit, "positive");
        }
      }
    }
    if (Array.isArray(rawFlags.negative_hits)) {
      for (const hit of rawFlags.negative_hits) {
        if (typeof hit === "string" && hit.trim()) {
          pushUnique(hit, "negative");
        }
      }
    }
  }
  return badges;
}

function extractFeatureAttributions(rationale: RationaleData | null): FeatureAttribution[] {
  const raw = rationale?.feature_attributions;
  const list: FeatureAttribution[] = Array.isArray(raw)
    ? raw
    : raw && typeof raw === "object"
      ? [...(Array.isArray(raw.positive) ? raw.positive : []), ...(Array.isArray(raw.negative) ? raw.negative : [])]
      : [];
  return list
    .filter(
      (item): item is FeatureAttribution =>
        Boolean(item) &&
        typeof item === "object" &&
        typeof item.contribution === "number" &&
        Number.isFinite(item.contribution) &&
        Math.abs(item.contribution) > 1e-6
    )
    .sort((a, b) => Math.abs(b.contribution) - Math.abs(a.contribution))
    .slice(0, 8);
}

function computeUncertaintyScore(clip: Clip): number {
  const r = parseRationale(clip.rationale);
  if (typeof r?.uncertainty_score === "number" && Number.isFinite(r.uncertainty_score)) {
    return r.uncertainty_score;
  }
  const score = typeof clip.composite_score === "number" && Number.isFinite(clip.composite_score)
    ? clip.composite_score
    : 50;
  return 1 - Math.min(1, Math.abs(score - 50) / 50);
}

function extractOcrLines(rationale: RationaleData | null): string[] {
  if (!rationale?.ocr_text) return [];
  if (Array.isArray(rationale.ocr_text)) {
    return rationale.ocr_text.map(s => String(s).trim()).filter(Boolean);
  }
  return String(rationale.ocr_text)
    .split(/\r?\n/)
    .map(s => s.trim())
    .filter(Boolean);
}

function extractMedalEvents(rationale: RationaleData | null): string[] {
  if (!Array.isArray(rationale?.medal_events)) return [];
  return rationale.medal_events
    .map(ev => {
      if (typeof ev === "string") return ev.trim();
      const label = ev.label || ev.event || ev.name || ev.type || "Bookmark";
      const timeSec =
        typeof ev.time_s === "number"
          ? ev.time_s
          : typeof ev.timestamp_ms === "number"
          ? ev.timestamp_ms / 1000
          : null;
      return timeSec !== null ? `${label} (${timeSec.toFixed(1)}s)` : label;
    })
    .filter(Boolean);
}

export function ReviewQueue() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const videoRef = useRef<HTMLVideoElement>(null);
  const [selectedGame, setSelectedGame] = useState<string | null>(() => {
    const g = searchParams.get("game");
    return g && g.trim() ? g.trim() : null;
  });
  const [pendingCounts, setPendingCounts] = useState<PendingGameCount[]>([]);
  const [clips, setClips] = useState<Clip[]>([]);
  const [currentIdx, setCurrentIdx] = useState(0);
  const [mood, setMood] = useState<MoodKey>("viral");
  const [feedbackOpen, setFeedbackOpen] = useState(false);
  const [feedbackText, setFeedbackText] = useState("");
  const [feedbackState, setFeedbackState] = useState<Record<string, "agreed" | "disagreed">>({});
  const [submittingFeedback, setSubmittingFeedback] = useState(false);
  const [signals, setSignals] = useState<Array<{ signal_type: string; signal_value: number }>>([]);
  const [viewMode, setViewMode] = useState<"original" | "ai">("original");
  const [generatingAiEdit, setGeneratingAiEdit] = useState(false);
  const [inspectorOpen, setInspectorOpen] = useState(false);
  const [calibration, setCalibration] = useState<GameCalibration | null>(null);
  const [calibrationOpen, setCalibrationOpen] = useState(true);
  const [skillVersion, setSkillVersion] = useState<number | null>(null);
  const [evolvingSkill, setEvolvingSkill] = useState(false);
  const [smartLearningOrder, setSmartLearningOrder] = useState(false);
  const [clearDialogOpen, setClearDialogOpen] = useState(false);
  const [clearingQueue, setClearingQueue] = useState(false);
  const [suggestedNote, setSuggestedNote] = useState<string | null>(null);
  const [suggestedChips, setSuggestedChips] = useState<string[]>([]);
  const [loadingSuggestion, setLoadingSuggestion] = useState(false);
  const [suggestionDismissed, setSuggestionDismissed] = useState(false);
  const suggestionReqIdRef = useRef(0);
  const [postRejectNote, setPostRejectNote] = useState<{
    clipId: string;
    gameId: string | null;
    title: string;
    note: string;
    chips: string[];
    loading: boolean;
  } | null>(null);

  const loadCalibration = useCallback(async (gameId: string | null | undefined) => {
    const effectiveId = (gameId && gameId.trim()) ? gameId : "generic";
    try {
      const cal = await invoke<GameCalibration>("get_game_calibration", { gameId: effectiveId });
      setCalibration(cal);
    } catch {
      setCalibration(null);
    }
    try {
      const skills = await invoke<GameSkillVersionSummary[]>("list_game_skills");
      const matched = skills.find(s => s.game_id.toLowerCase() === effectiveId.toLowerCase());
      setSkillVersion(matched ? matched.version : null);
    } catch {
      setSkillVersion(null);
    }
  }, []);

  const loadPendingCounts = useCallback(async () => {
    try {
      const counts = await invoke<PendingGameCount[]>("get_pending_counts_by_game");
      setPendingCounts(Array.isArray(counts) ? counts.filter(c => c.count > 0) : []);
    } catch {
      setPendingCounts([]);
    }
  }, []);

  const loadPending = useCallback(async (gameFilter: string | null) => {
    try {
      const result = await invoke<Clip[]>("list_pending_review_clips", {
        gameId: gameFilter,
        limit: 200,
      });
      setClips(result);
    } catch {
      try {
        const fallback = await invoke<Clip[]>("list_clips", {
          gameId: gameFilter,
          status: null,
          limit: 200,
        });
        setClips(fallback.filter((c) => c.status === "detected" || c.status === "scored"));
      } catch {
        setClips([]);
      }
    }
  }, []);

  useEffect(() => {
    loadPending(selectedGame);
  }, [selectedGame, loadPending]);

  useEffect(() => {
    loadPendingCounts();
  }, [loadPendingCounts]);

  const handleSelectGame = useCallback((gameId: string | null) => {
    setSelectedGame(gameId);
    setCurrentIdx(0);
    setInspectorOpen(false);
    setFeedbackOpen(false);
    if (gameId) {
      setSearchParams({ game: gameId }, { replace: true });
    } else {
      setSearchParams({}, { replace: true });
    }
  }, [setSearchParams]);

  const orderedClips = useMemo(() => {
    if (!smartLearningOrder) return clips;
    return [...clips].sort((a, b) => computeUncertaintyScore(b) - computeUncertaintyScore(a));
  }, [clips, smartLearningOrder]);

  const clip = orderedClips[currentIdx];

  // Default to AI Edit view when available, otherwise Original
  useEffect(() => {
    if (!clip) return;
    setViewMode(clip.edited_clip_path ? "ai" : "original");
  }, [clip?.id, clip?.edited_clip_path]);

  useEffect(() => {
    if (!clip) { setSignals([]); return; }
    invoke<Array<Record<string, unknown>>>("get_clip_signals", { clipId: clip.id })
      .then(s => {
        const grouped: Record<string, number> = {};
        for (const sig of s) {
          const t = sig.signal_type as string;
          grouped[t] = Math.max(grouped[t] ?? 0, sig.signal_value as number);
        }
        setSignals(Object.entries(grouped).map(([signal_type, signal_value]) => ({ signal_type, signal_value })));
      })
      .catch(() => setSignals([]));
  }, [clip?.id]);

  useEffect(() => {
    loadCalibration(clip?.game_id);
  }, [clip?.game_id, loadCalibration]);

  useEffect(() => {
    suggestionReqIdRef.current += 1;
    setSuggestedNote(null);
    setSuggestedChips([]);
    setLoadingSuggestion(false);
    setSuggestionDismissed(false);
  }, [clip?.id]);

  const requestSuggestedNote = useCallback(async (targetClip: Clip, verdict: "reject" | "approve" = "reject") => {
    const reqId = ++suggestionReqIdRef.current;
    setLoadingSuggestion(true);
    setSuggestionDismissed(false);
    const fallback = buildLocalFallbackSuggestion(targetClip);
    try {
      const res = await invoke<SuggestedReviewNoteResult>("suggest_review_note", {
        clipId: targetClip.id,
        verdict,
      });
      if (reqId !== suggestionReqIdRef.current) return;
      const drafted = (res?.suggested_note ?? res?.note ?? res?.draft_note ?? "").trim();
      const rawChips = Array.isArray(res?.suggested_chips)
        ? res.suggested_chips
        : Array.isArray(res?.chips)
          ? res.chips
          : [];
      const cleanChips = rawChips.map(c => String(c).trim()).filter(Boolean);
      setSuggestedNote(drafted || fallback.note);
      setSuggestedChips(cleanChips.length > 0 ? cleanChips : fallback.chips);
    } catch {
      if (reqId !== suggestionReqIdRef.current) return;
      setSuggestedNote(fallback.note);
      setSuggestedChips(fallback.chips);
    } finally {
      if (reqId === suggestionReqIdRef.current) {
        setLoadingSuggestion(false);
      }
    }
  }, []);

  const handleToggleFeedback = useCallback(() => {
    if (!clip) return;
    setFeedbackOpen(prev => {
      const next = !prev;
      if (next && !suggestedNote && !loadingSuggestion) {
        void requestSuggestedNote(clip, "reject");
      }
      return next;
    });
  }, [clip, suggestedNote, loadingSuggestion, requestSuggestedNote]);

  const handleAction = useCallback(async (action: "approve" | "reject" | "skip" | "favorite") => {
    if (!clip) return;
    const hadWrittenNote = Boolean(feedbackText.trim());
    const actedClip = clip;

    if (action !== "skip") {
      const newStatus = action === "reject" ? "rejected" : "approved";
      try {
        await invoke("update_clip_status", { clipId: clip.id, newStatus });
        await invoke("submit_clip_feedback", {
          feedbackJson: JSON.stringify({
            id: crypto.randomUUID(),
            clip_id: clip.id,
            action,
            rating: null,
            rationale_agreed: feedbackOpen ? false : null,
            written_reason: feedbackText.trim() || null,
            feedback_at: new Date().toISOString(),
          }),
        });
        toast.success(
          action === "reject" ? "Clip rejected — AI will learn from this" :
          action === "favorite" ? "Clip favorited & approved" :
          "Clip approved"
        );
        loadCalibration(clip.game_id);
        loadPendingCounts();
      } catch (e) {
        toast.error(`Feedback failed: ${e}`);
        return;
      }
    }

    setFeedbackOpen(false);
    setFeedbackText("");
    setInspectorOpen(false);
    if (action === "skip") {
      // Allow advancing past the final clip so the user reaches "All clips reviewed"
      setCurrentIdx(i => i + 1);
    } else {
      const reviewedId = clip.id;
      setClips(prev => {
        const remaining = prev.filter(c => c.id !== reviewedId);
        setCurrentIdx(i => (remaining.length === 0 ? 0 : Math.min(i, remaining.length - 1)));
        return remaining;
      });

      if (action === "reject" && !hadWrittenNote) {
        const fallback = buildLocalFallbackSuggestion(actedClip);
        setPostRejectNote({
          clipId: actedClip.id,
          gameId: actedClip.game_id ?? null,
          title: actedClip.title ?? "Rejected Clip",
          note: fallback.note,
          chips: fallback.chips,
          loading: true,
        });
        invoke<SuggestedReviewNoteResult>("suggest_review_note", {
          clipId: actedClip.id,
          verdict: "reject",
        })
          .then(res => {
            const drafted = (res?.suggested_note ?? res?.note ?? res?.draft_note ?? "").trim();
            const rawChips = Array.isArray(res?.suggested_chips)
              ? res.suggested_chips
              : Array.isArray(res?.chips)
                ? res.chips
                : [];
            const cleanChips = rawChips.map(c => String(c).trim()).filter(Boolean);
            setPostRejectNote(curr =>
              curr && curr.clipId === actedClip.id
                ? {
                    ...curr,
                    note: drafted || curr.note,
                    chips: cleanChips.length > 0 ? cleanChips : curr.chips,
                    loading: false,
                  }
                : curr
            );
          })
          .catch(() => {
            setPostRejectNote(curr =>
              curr && curr.clipId === actedClip.id ? { ...curr, loading: false } : curr
            );
          });
      } else {
        setPostRejectNote(null);
      }
    }
  }, [clip, feedbackOpen, feedbackText, loadCalibration, loadPendingCounts]);

  useEffect(() => {
    const handleKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement | null)?.tagName?.toLowerCase();
      if (feedbackOpen || tag === "textarea" || tag === "input") return;
      switch (e.key.toLowerCase()) {
        case "j": handleAction("reject"); break;
        case "l": handleAction("approve"); break;
        case "k": handleAction("skip"); break;
        case "f": handleAction("favorite"); break;
      }
    };
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [feedbackOpen, handleAction]);

  const handleAgree = async () => {
    if (!clip || submittingFeedback) return;
    setSubmittingFeedback(true);
    try {
      await invoke("submit_clip_feedback", {
        feedbackJson: JSON.stringify({
          id: crypto.randomUUID(),
          clip_id: clip.id,
          action: "approve",
          rating: 5,
          rationale_agreed: true,
          written_reason: null,
          feedback_at: new Date().toISOString(),
        }),
      });
      setFeedbackState(prev => ({ ...prev, [clip.id]: "agreed" }));
      setFeedbackOpen(false);
      toast.success("Agreed with AI rationale — saved to learning profile");
      loadCalibration(clip.game_id);
    } catch (e) {
      toast.error(`Failed to save agreement: ${e}`);
    } finally {
      setSubmittingFeedback(false);
    }
  };

  const handleDisagreeSubmit = async () => {
    if (!clip || submittingFeedback) return;
    setSubmittingFeedback(true);
    try {
      await invoke("submit_clip_feedback", {
        feedbackJson: JSON.stringify({
          id: crypto.randomUUID(),
          clip_id: clip.id,
          action: "reject",
          rating: 1,
          rationale_agreed: false,
          written_reason: feedbackText.trim() || "User disagreed with AI rationale",
          feedback_at: new Date().toISOString(),
        }),
      });
      setFeedbackState(prev => ({ ...prev, [clip.id]: "disagreed" }));
      setFeedbackOpen(false);
      setFeedbackText("");
      toast.success("Feedback saved — future AI scoring will calibrate from this");
      loadCalibration(clip.game_id);
    } catch (e) {
      toast.error(`Failed to submit feedback: ${e}`);
    } finally {
      setSubmittingFeedback(false);
    }
  };

  const handleCritiqueChip = (chip: string) => {
    setFeedbackText(prev => {
      const trimmed = prev.trim();
      if (!trimmed) return chip;
      if (trimmed.toLowerCase().includes(chip.toLowerCase())) return prev;
      return `${trimmed}; ${chip}`;
    });
  };

  const handleApproveSuggestedNote = async (outcome: "reject" | "keep") => {
    if (!clip || submittingFeedback) return;
    const noteText = feedbackText.trim() || suggestedNote?.trim() || "User disagreed with AI rationale";
    setSubmittingFeedback(true);
    try {
      const newStatus = outcome === "reject" ? "rejected" : "approved";
      const action = outcome === "reject" ? "reject" : "approve";
      await invoke("update_clip_status", { clipId: clip.id, newStatus });
      await invoke("submit_clip_feedback", {
        feedbackJson: JSON.stringify({
          id: crypto.randomUUID(),
          clip_id: clip.id,
          action,
          rating: outcome === "reject" ? 1 : 4,
          rationale_agreed: false,
          written_reason: noteText,
          feedback_at: new Date().toISOString(),
        }),
      });
      setFeedbackState(prev => ({ ...prev, [clip.id]: "disagreed" }));
      setFeedbackOpen(false);
      setFeedbackText("");
      setInspectorOpen(false);
      setPostRejectNote(null);
      toast.success(
        outcome === "reject"
          ? "AI note approved & clip rejected — AI will learn from this"
          : "AI note approved & clip kept — AI will learn from this"
      );
      loadCalibration(clip.game_id);
      loadPendingCounts();
      const reviewedId = clip.id;
      setClips(prev => {
        const remaining = prev.filter(c => c.id !== reviewedId);
        setCurrentIdx(i => (remaining.length === 0 ? 0 : Math.min(i, remaining.length - 1)));
        return remaining;
      });
    } catch (e) {
      toast.error(`Failed to apply review note: ${e}`);
    } finally {
      setSubmittingFeedback(false);
    }
  };

  const handleSavePostRejectNote = async (overrideText?: string) => {
    if (!postRejectNote || submittingFeedback) return;
    const noteText = (overrideText ?? postRejectNote.note).trim();
    if (!noteText) {
      setPostRejectNote(null);
      return;
    }
    setSubmittingFeedback(true);
    try {
      await invoke("submit_clip_feedback", {
        feedbackJson: JSON.stringify({
          id: crypto.randomUUID(),
          clip_id: postRejectNote.clipId,
          action: "reject",
          rating: 1,
          rationale_agreed: false,
          written_reason: noteText,
          feedback_at: new Date().toISOString(),
        }),
      });
      toast.success("AI note attached to rejected clip — AI will learn from this");
      loadCalibration(postRejectNote.gameId);
      setPostRejectNote(null);
    } catch (e) {
      toast.error(`Failed to save review note: ${e}`);
    } finally {
      setSubmittingFeedback(false);
    }
  };

  const handleClearPendingQueue = async (reprocess: boolean) => {
    if (clearingQueue) return;
    setClearingQueue(true);
    const scopedGameId = !selectedGame || selectedGame === "all" ? null : selectedGame;
    try {
      const res = await invoke<ClearPendingQueueResult>("clear_pending_review_queue", {
        gameId: scopedGameId,
        reprocess,
      });
      const cleared = res?.cleared_count ?? res?.cleared ?? scopedPendingCount;
      const queued =
        res?.queued_videos ??
        res?.reprocessed_videos ??
        res?.queued_count ??
        res?.reprocess_queued ??
        res?.videos_queued ??
        0;
      if (reprocess) {
        toast.success(
          `Cleared ${cleared} pending ${cleared === 1 ? "clip" : "clips"}${
            queued > 0
              ? ` and queued ${queued} ${queued === 1 ? "video" : "videos"} for reprocessing with updated AI`
              : " and queued reprocessing with updated AI"
          }`
        );
      } else {
        toast.success(
          `Cleared ${cleared} pending ${cleared === 1 ? "clip" : "clips"} — approved/rejected clips & AI learning preserved`
        );
      }
      setClearDialogOpen(false);
      setFeedbackOpen(false);
      setInspectorOpen(false);
      setPostRejectNote(null);
      setCurrentIdx(0);
      await Promise.all([loadPending(selectedGame), loadPendingCounts()]);
    } catch (e) {
      toast.error(`Clear queue failed: ${e}`);
    } finally {
      setClearingQueue(false);
    }
  };

  const handleEvolveSkill = async () => {
    if (!clip || evolvingSkill) return;
    const targetGameId = clip.game_id || "generic";
    setEvolvingSkill(true);
    try {
      const res = await invoke<{ skill: { version: number; game_name?: string }; changes_summary: string }>("evolve_game_skill", {
        gameId: targetGameId,
      });
      const nextVer = res?.skill?.version;
      if (typeof nextVer === "number") {
        setSkillVersion(nextVer);
      }
      toast.success(
        `Game Skill evolved to v${nextVer ?? "new"}${res?.changes_summary ? ` — ${res.changes_summary}` : ""}`
      );
      await loadCalibration(targetGameId);
    } catch (e) {
      toast.error(`Skill evolution failed: ${e}`);
    } finally {
      setEvolvingSkill(false);
    }
  };

  const handleGenerateAiEdit = async () => {
    if (!clip || generatingAiEdit) return;
    setGeneratingAiEdit(true);
    toast.info("Rendering AI-recommended edit...");
    try {
      const res = await invoke<{ edited_clip_path: string }>("generate_ai_edit", { clipId: clip.id });
      if (res?.edited_clip_path) {
        setClips(prev => prev.map(c => c.id === clip.id ? { ...c, edited_clip_path: res.edited_clip_path } : c));
        setViewMode("ai");
        toast.success("AI Edit ready — toggle Original vs AI Edit to compare");
      }
    } catch (e) {
      toast.error(`AI Edit failed: ${e}`);
    } finally {
      setGeneratingAiEdit(false);
    }
  };

  const totalPendingCount = pendingCounts.reduce((acc, g) => acc + g.count, 0) || clips.length;
  const scopedPendingCount =
    selectedGame && selectedGame !== "all"
      ? (pendingCounts.find(g => g.game_id.toLowerCase() === selectedGame.toLowerCase())?.count ?? clips.length)
      : totalPendingCount;
  const scopeLabel = selectedGame && selectedGame !== "all" ? formatGameLabel(selectedGame) : "All Games";

  const clearReprocessButton = (
    <Button
      type="button"
      size="sm"
      variant="outline"
      data-testid="clear-reprocess-queue-btn"
      disabled={scopedPendingCount === 0 || clearingQueue}
      className="h-8 rounded-full px-3 text-xs gap-1.5"
      onClick={() => setClearDialogOpen(prev => !prev)}
      title="Clear pending review clips and optionally reprocess source videos with updated AI"
    >
      <RotateCcw className="h-3.5 w-3.5" />
      <span>Clear &amp; Reprocess</span>
    </Button>
  );

  const clearConfirmDialog = clearDialogOpen && (
    <Card
      role="dialog"
      aria-label="Clear and reprocess pending review queue"
      data-testid="clear-reprocess-dialog"
      className="border-amber-500/40 bg-card/95 shadow-md"
    >
      <CardContent className="py-3.5 px-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div className="space-y-1">
          <p className="text-sm font-semibold">
            Clear {scopedPendingCount} pending {scopedPendingCount === 1 ? "clip" : "clips"} ({scopeLabel})?
          </p>
          <p className="text-xs text-muted-foreground">
            Approved &amp; rejected clips and all AI learning history are preserved. Reprocessing re-scores the source videos with your updated AI skill.
          </p>
        </div>
        <div className="flex items-center gap-2 flex-wrap shrink-0">
          <Button
            type="button"
            size="sm"
            variant="default"
            className="h-8 text-xs"
            disabled={clearingQueue}
            onClick={() => handleClearPendingQueue(true)}
          >
            {clearingQueue ? "Working..." : "Clear & Reprocess with New AI"}
          </Button>
          <Button
            type="button"
            size="sm"
            variant="outline"
            className="h-8 text-xs"
            disabled={clearingQueue}
            onClick={() => handleClearPendingQueue(false)}
          >
            Clear Pending Only
          </Button>
          <Button
            type="button"
            size="sm"
            variant="ghost"
            className="h-8 text-xs"
            disabled={clearingQueue}
            onClick={() => setClearDialogOpen(false)}
          >
            Cancel
          </Button>
        </div>
      </CardContent>
    </Card>
  );

  const postRejectBanner = postRejectNote && (
    <Card
      data-testid="post-reject-ai-note"
      className="border-primary/35 bg-primary/5 shadow-sm"
    >
      <CardContent className="py-2.5 px-3.5 space-y-2 text-xs">
        <div className="flex items-center justify-between gap-2 flex-wrap">
          <div className="flex items-center gap-1.5 font-medium">
            <Sparkles className="h-3.5 w-3.5 text-primary shrink-0" />
            <span>Quick AI Note for rejected clip &ldquo;{postRejectNote.title}&rdquo;</span>
          </div>
          <div className="flex items-center gap-1.5">
            <Button
              type="button"
              size="sm"
              variant="default"
              className="h-6 px-2.5 text-[11px] gap-1"
              disabled={submittingFeedback}
              onClick={() => handleSavePostRejectNote()}
            >
              <Check className="h-3 w-3" />
              <span>Approve Note</span>
            </Button>
            <Button
              type="button"
              size="sm"
              variant="ghost"
              className="h-6 px-2 text-[11px] gap-1"
              onClick={() => setPostRejectNote(null)}
            >
              <X className="h-3 w-3" />
              <span>Skip Note</span>
            </Button>
          </div>
        </div>
        <p className="text-muted-foreground">
          {postRejectNote.loading ? "Drafting 1-sentence note..." : postRejectNote.note}
        </p>
        {postRejectNote.chips.length > 0 && (
          <div className="flex flex-wrap gap-1">
            {postRejectNote.chips.map(chipLabel => (
              <Button
                key={chipLabel}
                type="button"
                size="sm"
                variant="outline"
                className="h-6 px-2 text-[10px]"
                disabled={submittingFeedback}
                onClick={() => handleSavePostRejectNote(chipLabel)}
              >
                {chipLabel}
              </Button>
            ))}
          </div>
        )}
      </CardContent>
    </Card>
  );

  const gameFilterBar = (
    <div
      data-testid="review-game-filter"
      className="flex items-center gap-1.5 flex-wrap rounded-lg border border-border/70 bg-card/80 px-2.5 py-2"
    >
      <Button
        type="button"
        size="sm"
        variant={selectedGame === null ? "default" : "outline"}
        className="h-7 rounded-full px-3 text-xs"
        onClick={() => handleSelectGame(null)}
      >
        All Games ({totalPendingCount})
      </Button>
      {pendingCounts.map(g => {
        const isActive = selectedGame?.toLowerCase() === g.game_id.toLowerCase();
        return (
          <Button
            key={g.game_id}
            type="button"
            size="sm"
            variant={isActive ? "default" : "outline"}
            className="h-7 rounded-full px-3 text-xs"
            onClick={() => handleSelectGame(g.game_id)}
          >
            {formatGameLabel(g.game_id)} ({g.count})
          </Button>
        );
      })}
    </div>
  );

  if (clips.length === 0) {
    return (
      <div className="space-y-4">
        <div className="flex items-center justify-between flex-wrap gap-2">
          <h2 className="text-2xl font-bold tracking-tight">Review</h2>
          {clearReprocessButton}
        </div>
        {clearConfirmDialog}
        {postRejectBanner}
        {(pendingCounts.length > 0 || selectedGame !== null) && gameFilterBar}
        <Card className={BENTO_CARD}>
          <CardContent className="py-16 text-center">
            <p className="text-muted-foreground text-lg">
              {selectedGame ? `No pending clips for ${formatGameLabel(selectedGame)}.` : "Nothing to review. Go play."}
            </p>
            <p className="text-muted-foreground text-sm mt-2">
              {selectedGame ? "Select another game filter above or view All Games." : "Clips appear here after a session is processed."}
            </p>
          </CardContent>
        </Card>
      </div>
    );
  }

  if (!clip) {
    return (
      <div className="space-y-4">
        <div className="flex items-center justify-between flex-wrap gap-2">
          <h2 className="text-2xl font-bold tracking-tight">Review</h2>
          {clearReprocessButton}
        </div>
        {clearConfirmDialog}
        {postRejectBanner}
        {(pendingCounts.length > 0 || selectedGame !== null) && gameFilterBar}
        <Card className={BENTO_CARD}>
          <CardContent className="py-16 text-center">
            <p className="text-lg">All clips reviewed.</p>
            <Button className="mt-4" onClick={() => setCurrentIdx(0)}>Start Over</Button>
          </CardContent>
        </Card>
      </div>
    );
  }

  const rationale = parseRationale(clip.rationale);
  const ocrLines = extractOcrLines(rationale);
  const ocrFlags = extractOcrFlagBadges(rationale?.ocr_flags);
  const medalEvents = extractMedalEvents(rationale);
  const featureAttributions = extractFeatureAttributions(rationale);
  const maxAttributionAbs = featureAttributions.reduce(
    (max, item) => Math.max(max, Math.abs(item.contribution)),
    0.01
  );
  const hasOcrData = ocrLines.length > 0 || ocrFlags.length > 0;
  const viralFit = rationale?.viral_fit ?? null;
  const hasViralFit = Boolean(
    viralFit &&
      (typeof viralFit.viral_fit_score === "number" ||
        Boolean(viralFit.duration_fit) ||
        (Array.isArray(viralFit.reasons) && viralFit.reasons.length > 0))
  );
  const hasInspectorData = Boolean(
    rationale?.llm_prompt ||
      rationale?.llm_raw_output ||
      hasOcrData ||
      hasViralFit ||
      medalEvents.length > 0 ||
      featureAttributions.length > 0
  );
  const activeCritiqueChips = suggestedChips.length > 0 ? suggestedChips : [...CRITIQUE_CHIPS];
  const critiquePanel = feedbackOpen && (
    <div className="space-y-2 pt-1">
      {!suggestionDismissed && (loadingSuggestion || suggestedNote) && (
        <div
          data-testid="ai-suggested-note-card"
          className="rounded-md border border-primary/35 bg-primary/5 p-2.5 space-y-2"
        >
          <div className="flex items-center justify-between gap-1.5">
            <span className="inline-flex items-center gap-1 text-[11px] font-semibold text-primary">
              <Sparkles className="h-3 w-3" />
              AI-Suggested Note
            </span>
            {loadingSuggestion && (
              <span className="text-[10px] text-muted-foreground">Drafting...</span>
            )}
          </div>
          <p className="text-[11px] text-foreground/90 leading-snug">
            {loadingSuggestion
              ? "Analyzing clip signals & HUD cues to draft a 1-sentence note..."
              : suggestedNote}
          </p>
          <div className="flex flex-wrap gap-1.5">
            <Button
              type="button"
              size="sm"
              data-testid="approve-ai-note-btn"
              variant="default"
              className="text-[11px] h-6 px-2 gap-1"
              disabled={submittingFeedback || loadingSuggestion}
              onClick={() => handleApproveSuggestedNote("reject")}
            >
              <Check className="h-3 w-3" />
              <span>✓ Approve Note &amp; Reject</span>
            </Button>
            <Button
              type="button"
              size="sm"
              variant="secondary"
              className="text-[11px] h-6 px-2 gap-1"
              disabled={submittingFeedback || loadingSuggestion}
              onClick={() => handleApproveSuggestedNote("keep")}
            >
              <span>✓ Approve Note &amp; Keep</span>
            </Button>
            <Button
              type="button"
              size="sm"
              variant="ghost"
              className="text-[11px] h-6 px-2"
              disabled={submittingFeedback}
              onClick={() => setSuggestionDismissed(true)}
            >
              ✕ Skip Note
            </Button>
          </div>
        </div>
      )}
      <div className="flex flex-wrap gap-1" aria-label="Quick critique tags">
        {activeCritiqueChips.map(chipLabel => {
          const selected = feedbackText.toLowerCase().includes(chipLabel.toLowerCase());
          return (
            <Button
              key={chipLabel}
              type="button"
              size="sm"
              variant={selected ? "default" : "outline"}
              className="text-[11px] h-6 px-2"
              onClick={() => handleCritiqueChip(chipLabel)}
            >
              {chipLabel}
            </Button>
          );
        })}
      </div>
      <textarea
        className="w-full text-xs bg-muted rounded p-2 resize-none h-20"
        placeholder="What did the AI get wrong? (e.g. better for a montage, weak standalone)"
        value={feedbackText}
        onChange={e => setFeedbackText(e.target.value)}
      />
      <div className="flex gap-1">
        <Button size="sm" className="text-xs h-7" disabled={submittingFeedback} onClick={handleDisagreeSubmit}>
          {submittingFeedback ? "Saving..." : "Submit Feedback"}
        </Button>
        <Button variant="ghost" size="sm" className="text-xs h-7" onClick={() => setFeedbackOpen(false)}>Cancel</Button>
      </div>
    </div>
  );
  const parsedMoods = parseMoodScores(clip.mood_scores as unknown as Record<string, number> | string | null);
  const moodScore = Math.round(parsedMoods?.[mood] ?? clip.composite_score ?? 0);
  const activePath = viewMode === "ai" && clip.edited_clip_path
    ? clip.edited_clip_path
    : (clip.clip_path || clip.source_video);
  const hasExtractedClip = Boolean(
    (viewMode === "ai" && clip.edited_clip_path) || clip.clip_path
  );
  const recBadge = formatRecBadge(
    clip.format_recommendation ?? rationale?.format_recommendation,
    clip.collection_theme ?? rationale?.collection_theme
  );
  const clipFbState = feedbackState[clip.id];

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between flex-wrap gap-2">
        <div>
          <h2 className="text-2xl font-bold tracking-tight">Review</h2>
          <p className="text-muted-foreground text-sm">
            {currentIdx + 1} of {orderedClips.length} waiting{selectedGame ? ` · ${formatGameLabel(selectedGame)}` : ""}
            {smartLearningOrder ? " · Smart Learning Order" : ""}
          </p>
        </div>
        <div className="flex items-center gap-2 flex-wrap">
          {clearReprocessButton}
          <Button
            type="button"
            size="sm"
            data-testid="smart-learning-toggle"
            aria-pressed={smartLearningOrder}
            variant={smartLearningOrder ? "default" : "outline"}
            className="h-8 rounded-full px-3 text-xs"
            onClick={() => {
              setSmartLearningOrder(prev => !prev);
              setCurrentIdx(0);
            }}
            title="Prioritize borderline clips with highest model uncertainty to calibrate the AI faster"
          >
            Smart Learning Order
          </Button>
          <span className="text-xs text-muted-foreground">Mood:</span>
          <Tabs value={mood} onValueChange={v => setMood(v as MoodKey)}>
            <TabsList>
              {MOOD_KEYS.map(m => (
                <TabsTrigger key={m} value={m} className="capitalize">{m}</TabsTrigger>
              ))}
            </TabsList>
          </Tabs>
        </div>
      </div>

      {clearConfirmDialog}
      {postRejectBanner}
      {gameFilterBar}

      <div className="grid grid-cols-[1fr_340px] gap-4">
        <div className="space-y-4">
          <Card className={BENTO_CARD}>
            <CardContent className="pt-4 space-y-3">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5">
                  <Button
                    size="sm"
                    variant={viewMode === "original" ? "default" : "outline"}
                    className="text-xs h-7"
                    onClick={() => setViewMode("original")}
                  >
                    Original
                  </Button>
                  {clip.edited_clip_path ? (
                    <Button
                      size="sm"
                      variant={viewMode === "ai" ? "default" : "outline"}
                      className="text-xs h-7"
                      onClick={() => setViewMode("ai")}
                    >
                      AI Edit
                    </Button>
                  ) : (
                    <Button
                      size="sm"
                      variant="outline"
                      className="text-xs h-7"
                      disabled={generatingAiEdit}
                      onClick={handleGenerateAiEdit}
                    >
                      {generatingAiEdit ? "Rendering AI Edit..." : "Generate AI Edit"}
                    </Button>
                  )}
                </div>
                <Button
                  size="sm"
                  variant="ghost"
                  className="text-xs h-7"
                  onClick={() => navigate(`/editor?clipId=${clip.id}`)}
                >
                  Open in Editor
                </Button>
              </div>

              {activePath ? (
                <video
                  key={`${clip.id}-${viewMode}-${activePath}`}
                  ref={videoRef}
                  src={convertFileSrc(activePath)}
                  controls
                  onLoadedMetadata={() => {
                    if (!hasExtractedClip && videoRef.current) {
                      videoRef.current.currentTime = Math.max(0, clip.start_time_ms / 1000);
                    }
                  }}
                  onTimeUpdate={() => {
                    if (!hasExtractedClip && videoRef.current && clip.end_time_ms > 0) {
                      if (videoRef.current.currentTime >= clip.end_time_ms / 1000) {
                        videoRef.current.pause();
                        videoRef.current.currentTime = Math.max(0, clip.start_time_ms / 1000);
                      }
                    }
                  }}
                  className="w-full rounded-lg"
                  style={{ maxHeight: 340, background: "#000" }}
                />
              ) : (
                <div className="aspect-video bg-muted rounded-lg flex items-center justify-center">
                  <span className="text-muted-foreground text-sm">No video file available</span>
                </div>
              )}

              <div className="flex gap-2 justify-center flex-wrap">
                <Button variant="outline" onClick={() => handleAction("reject")}>Reject (J)</Button>
                <Button onClick={() => handleAction("approve")}>Approve (L)</Button>
                <Button
                  data-testid="review-edit-approve-btn"
                  variant="default"
                  className="bg-amber-500 hover:bg-amber-400 text-zinc-950 font-semibold"
                  onClick={() =>
                    navigate(
                      `/editor?clipId=${clip.id}&fromReview=1${selectedGame ? `&reviewGame=${encodeURIComponent(selectedGame)}` : ""}`
                    )
                  }
                >
                  Edit &amp; Approve
                </Button>
                <Button variant="secondary" onClick={() => handleAction("skip")}>Skip (K)</Button>
                <Button variant="ghost" onClick={() => handleAction("favorite")}>Favorite (F)</Button>
              </div>
            </CardContent>
          </Card>
        </div>

        <div className="space-y-3">
          <div className="space-y-1.5">
            <div className="flex items-center gap-2 flex-wrap">
              <Badge variant="outline">{formatGameLabel(clip.game_id)}</Badge>
              {recBadge && <Badge variant={recBadge.variant} className="text-[11px]">{recBadge.label}</Badge>}
              {medalEvents.length > 0 && (
                <Badge
                  data-testid="review-medal-badge"
                  variant="secondary"
                  className="text-[11px] border-amber-500/40 bg-amber-500/10 text-amber-300"
                >
                  Medal: {medalEvents.length} {medalEvents.length === 1 ? "event" : "events"}
                </Badge>
              )}
              {hasOcrData && (
                <Badge
                  data-testid="review-ocr-badge"
                  variant="secondary"
                  className="text-[11px] border-cyan-500/40 bg-cyan-500/10 text-cyan-300"
                >
                  HUD OCR
                </Badge>
              )}
            </div>
            <div className="font-medium text-sm">{clip.title ?? "Untitled Clip"}</div>
            {clip.transcript && (
              <p className="text-xs text-muted-foreground line-clamp-2">{clip.transcript}</p>
            )}
          </div>

          <Separator />

          <div className="grid grid-cols-2 gap-3">
            <div className="text-center">
              <span className={`text-2xl font-bold ${scoreTone(moodScore)}`}>{moodScore}</span>
              <div className="text-xs text-muted-foreground capitalize">{mood}</div>
            </div>
            <div className="text-center">
              <span className="text-2xl font-bold">{((clip.decima_confidence ?? 0) * 100).toFixed(0)}%</span>
              <div className="text-xs text-muted-foreground">Confidence</div>
            </div>
          </div>

          <ConfidenceBar value={clip.decima_confidence ?? 0} hasRationale={Boolean(rationale)} />

          {rationale && (
            <Card className={BENTO_CARD}>
              <CardHeader className="py-2 px-3">
                <CardTitle className="text-xs">AI Rationale</CardTitle>
              </CardHeader>
              <CardContent className="px-3 pb-3 space-y-2 text-xs">
                <div>
                  <span className="font-medium">What happened:</span>{" "}
                  <span className="text-muted-foreground">{rationale.what_happened}</span>
                </div>
                <div>
                  <span className="font-medium">Why scored well:</span>{" "}
                  <span className="text-muted-foreground">{rationale.why_scored}</span>
                </div>
                {rationale.mood_fit && (
                  <div>
                    <span className="font-medium">Mood fit:</span>{" "}
                    <span className="text-muted-foreground">{rationale.mood_fit[mood] ?? "N/A"}</span>
                  </div>
                )}
                {rationale.edit_suggestion && (
                  <div>
                    <span className="font-medium">Edit suggestion:</span>{" "}
                    <span className="text-muted-foreground">{rationale.edit_suggestion}</span>
                  </div>
                )}
                {rationale.trending_fit && (
                  <div>
                    <span className="font-medium">Trending fit:</span>{" "}
                    <span className="text-muted-foreground">{rationale.trending_fit}</span>
                  </div>
                )}
                <Separator />
                <div className="flex gap-2 items-center flex-wrap">
                  <Button
                    variant={clipFbState === "disagreed" ? "destructive" : "ghost"}
                    size="sm"
                    className="text-xs h-7"
                    disabled={submittingFeedback}
                    onClick={handleToggleFeedback}
                  >
                    {clipFbState === "disagreed" ? "Feedback saved" : "I disagree"}
                  </Button>
                  <Button
                    variant={clipFbState === "agreed" ? "default" : "ghost"}
                    size="sm"
                    className="text-xs h-7"
                    disabled={submittingFeedback}
                    onClick={handleAgree}
                  >
                    {clipFbState === "agreed" ? "Agreed" : "Agree"}
                  </Button>
                  {hasInspectorData && (
                    <Button
                      variant="outline"
                      size="sm"
                      className="text-xs h-7 ml-auto"
                      onClick={() => setInspectorOpen(o => !o)}
                    >
                      {inspectorOpen ? "Hide AI I/O" : "Inspect AI I/O"}
                    </Button>
                  )}
                </div>
                {inspectorOpen && hasInspectorData && (
                  <div className="space-y-2 pt-2 border-t border-border/60">
                    <div className="flex items-center justify-between text-[11px] text-muted-foreground">
                      <span>Model: <strong className="text-foreground">{rationale.llm_model ?? "qwen3:8b"}</strong></span>
                      <span>Skill: <strong className="text-foreground">{rationale.skill_name ?? "Default Gaming"}</strong></span>
                    </div>
                    {hasViralFit && viralFit && (
                      <div
                        data-testid="review-inspector-viral-fit"
                        className="rounded-md border border-border/70 bg-muted/40 p-2 space-y-1.5"
                      >
                        <div className="flex items-center gap-1.5 flex-wrap">
                          {typeof viralFit.viral_fit_score === "number" && (
                            <Badge
                              variant="secondary"
                              className={`text-[10px] tabular-nums ${
                                viralFit.viral_fit_score >= 75
                                  ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                                  : viralFit.viral_fit_score >= 50
                                    ? "border-amber-500/40 bg-amber-500/15 text-amber-300"
                                    : "border-rose-500/40 bg-rose-500/15 text-rose-300"
                              }`}
                            >
                              Viral Fit: {Math.round(viralFit.viral_fit_score)}/100
                            </Badge>
                          )}
                          {viralFit.duration_fit && (
                            <Badge variant="outline" className="text-[10px]">
                              {viralFit.duration_fit}
                            </Badge>
                          )}
                          {viralFit.benchmark_source && (
                            <span className="text-[10px] text-muted-foreground ml-auto truncate">
                              {viralFit.benchmark_source}
                            </span>
                          )}
                        </div>
                        {Array.isArray(viralFit.reasons) && viralFit.reasons.length > 0 && (
                          <ul className="list-disc pl-4 space-y-0.5 text-[10px] text-muted-foreground">
                            {viralFit.reasons.map((reason, idx) => (
                              <li key={`${reason}-${idx}`}>{reason}</li>
                            ))}
                          </ul>
                        )}
                      </div>
                    )}
                    {hasOcrData && (
                      <div data-testid="review-inspector-ocr">
                        <p className="text-[11px] font-medium mb-1">On-Screen HUD OCR Text</p>
                        {ocrFlags.length > 0 && (
                          <div className="flex flex-wrap gap-1 mb-1">
                            {ocrFlags.map((flag, i) => (
                              <Badge
                                key={`${flag.label}-${i}`}
                                variant="outline"
                                className={`text-[10px] ${
                                  flag.tone === "positive"
                                    ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-300"
                                    : flag.tone === "negative"
                                      ? "border-rose-500/40 bg-rose-500/10 text-rose-300"
                                      : "border-cyan-500/40 text-cyan-300"
                                }`}
                              >
                                {flag.label}
                              </Badge>
                            ))}
                          </div>
                        )}
                        {ocrLines.length > 0 && (
                          <pre className="text-[10px] font-mono bg-muted rounded p-2 max-h-28 overflow-auto whitespace-pre-wrap break-words">
                            {ocrLines.join("\n")}
                          </pre>
                        )}
                      </div>
                    )}
                    {featureAttributions.length > 0 && (
                      <div data-testid="review-inspector-attributions" className="space-y-1.5">
                        <p className="text-[11px] font-medium">Score Drivers (Feature Attribution)</p>
                        <div className="space-y-1">
                          {featureAttributions.map((attr, idx) => {
                            const isPositive = attr.contribution >= 0;
                            const pct = Math.min(100, Math.max(8, (Math.abs(attr.contribution) / maxAttributionAbs) * 100));
                            const displayLabel = attr.label?.trim() || attr.feature.replace(/[_-]+/g, " ");
                            return (
                              <div key={`${attr.feature}-${idx}`} className="flex items-center gap-2 text-[10px]">
                                <span className="w-28 truncate text-muted-foreground capitalize" title={displayLabel}>
                                  {displayLabel}
                                </span>
                                <div className="flex-1 h-1.5 rounded-full bg-muted overflow-hidden">
                                  <div
                                    className={`h-full rounded-full ${isPositive ? "bg-emerald-500" : "bg-rose-500"}`}
                                    style={{ width: `${pct}%` }}
                                  />
                                </div>
                                <span
                                  className={`w-12 text-right font-mono tabular-nums ${
                                    isPositive ? "text-emerald-400" : "text-rose-400"
                                  }`}
                                >
                                  {isPositive ? "+" : ""}
                                  {attr.contribution.toFixed(2)}
                                </span>
                              </div>
                            );
                          })}
                        </div>
                      </div>
                    )}
                    {medalEvents.length > 0 && (
                      <div data-testid="review-inspector-medal">
                        <p className="text-[11px] font-medium mb-1">Medal Bookmarks</p>
                        <div className="flex flex-wrap gap-1">
                          {medalEvents.map((ev, i) => (
                            <Badge key={`${ev}-${i}`} variant="secondary" className="text-[10px] border-amber-500/40 bg-amber-500/10 text-amber-300">
                              {ev}
                            </Badge>
                          ))}
                        </div>
                      </div>
                    )}
                    {rationale.llm_prompt && (
                      <div>
                        <p className="text-[11px] font-medium mb-1">Prompt Sent to LLM</p>
                        <pre className="text-[10px] font-mono bg-muted rounded p-2 max-h-36 overflow-auto whitespace-pre-wrap break-words">
                          {rationale.llm_prompt}
                        </pre>
                      </div>
                    )}
                    {rationale.llm_raw_output && (
                      <div>
                        <p className="text-[11px] font-medium mb-1">Raw LLM JSON Output</p>
                        <pre className="text-[10px] font-mono bg-muted rounded p-2 max-h-36 overflow-auto whitespace-pre-wrap break-words">
                          {rationale.llm_raw_output}
                        </pre>
                      </div>
                    )}
                  </div>
                )}
                {critiquePanel}
              </CardContent>
            </Card>
          )}

          {!rationale && (
            <Card className={BENTO_CARD}>
              <CardHeader className="py-2 px-3">
                <CardTitle className="text-xs">Clip Feedback</CardTitle>
              </CardHeader>
              <CardContent className="px-3 pb-3 space-y-2 text-xs">
                <div className="flex gap-2 items-center flex-wrap">
                  <Button
                    variant={clipFbState === "disagreed" ? "destructive" : "ghost"}
                    size="sm"
                    className="text-xs h-7"
                    disabled={submittingFeedback}
                    onClick={handleToggleFeedback}
                  >
                    {clipFbState === "disagreed" ? "Feedback saved" : "I disagree"}
                  </Button>
                  <Button
                    variant={clipFbState === "agreed" ? "default" : "ghost"}
                    size="sm"
                    className="text-xs h-7"
                    disabled={submittingFeedback}
                    onClick={handleAgree}
                  >
                    {clipFbState === "agreed" ? "Agreed" : "Agree"}
                  </Button>
                </div>
                {critiquePanel}
              </CardContent>
            </Card>
          )}

          <Card data-testid="review-calibration-card" className={BENTO_CARD}>
            <CardHeader
              role="button"
              tabIndex={0}
              aria-expanded={calibrationOpen}
              onClick={() => setCalibrationOpen(o => !o)}
              onKeyDown={e => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  setCalibrationOpen(o => !o);
                }
              }}
              className="py-2 px-3 flex flex-row items-center justify-between space-y-0 cursor-pointer hover:bg-muted/30 transition-colors select-none"
            >
              <CardTitle className="text-xs">Game Skill &amp; Calibration</CardTitle>
              <div className="flex items-center gap-1.5">
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  className="text-[11px] h-5 px-1.5 text-primary hover:text-primary"
                  onClick={e => {
                    e.stopPropagation();
                    navigate("/ai-brain");
                  }}
                >
                  AI Brain →
                </Button>
                <Badge variant="secondary" className="text-[10px]">
                  {formatGameLabel(clip.game_id || "generic")}{skillVersion != null ? ` v${skillVersion}` : ""}
                </Badge>
                {calibrationOpen ? (
                  <ChevronDown className="h-3.5 w-3.5 text-muted-foreground" />
                ) : (
                  <ChevronRight className="h-3.5 w-3.5 text-muted-foreground" />
                )}
              </div>
            </CardHeader>
            {calibrationOpen && (
              <CardContent className="px-3 pb-3 space-y-2 text-xs">
                <div className="text-[11px] text-muted-foreground tabular-nums">
                  Audio {(calibration?.signal_weights?.audio_scale ?? 1).toFixed(2)}× · Motion {(calibration?.signal_weights?.motion_scale ?? 1).toFixed(2)}× · Scene {(calibration?.signal_weights?.scene_scale ?? 1).toFixed(2)}× · Reaction {(calibration?.signal_weights?.reaction_scale ?? 1).toFixed(2)}×
                </div>
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[11px] text-muted-foreground">
                    {calibration?.feedback_since_evolution ?? 0} / {calibration?.evolve_threshold || 5} reviews to auto-evolve
                  </span>
                  <Button
                    size="sm"
                    variant="outline"
                    className="text-[11px] h-6 px-2 shrink-0"
                    disabled={evolvingSkill}
                    onClick={handleEvolveSkill}
                  >
                    {evolvingSkill ? "Evolving..." : "Evolve Skill Now"}
                  </Button>
                </div>
              </CardContent>
            )}
          </Card>

          <Card className={BENTO_CARD}>
            <CardHeader className="py-2 px-3">
              <CardTitle className="text-xs">Signal Breakdown</CardTitle>
            </CardHeader>
            <CardContent className="px-3 pb-3 space-y-1.5">
              {signals.length > 0 ? signals.map(s => (
                <SignalBar key={s.signal_type} label={s.signal_type} value={s.signal_value} />
              )) : (
                <p className="text-xs text-muted-foreground">No signal data available</p>
              )}
            </CardContent>
          </Card>

          {clip.transcript && (
            <Card className={BENTO_CARD}>
              <CardHeader className="py-2 px-3">
                <CardTitle className="text-xs">Transcript</CardTitle>
              </CardHeader>
              <CardContent className="px-3 pb-3">
                <p className="text-xs text-muted-foreground">{clip.transcript}</p>
              </CardContent>
            </Card>
          )}
        </div>
      </div>
    </div>
  );
}
