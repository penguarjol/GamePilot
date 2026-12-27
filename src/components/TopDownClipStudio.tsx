import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  Check,
  CheckCircle2,
  Clapperboard,
  Copy,
  ExternalLink,
  Film,
  Flame,
  Layers,
  Loader2,
  Music2,
  Plus,
  ShieldCheck,
  Sparkles,
  Subtitles,
  Trash2,
  Volume2,
  Wand2,
  X,
  Zap,
} from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import {
  autoPlanClipMemes,
  DEFAULT_TRENDING_MEME_TEMPLATES,
  DEFAULT_TRENDING_SFX_PACK,
  getTrendingMemeCatalog,
  renderAutoMemeClip,
  type AutoMemePlan,
  type MemeOverlayItem,
  type MemeSfxCue,
  type MemeSfxItem,
  type MemeTemplateItem,
  type RenderAutoMemeClipResult,
} from "@/lib/tauri";
import type { Clip } from "@/types";

export interface TopDownClipStudioProps {
  clip: Clip;
  allClips?: Clip[];
  onSelectClip?: (clip: Clip) => void;
  onClose?: () => void;
  onRenderComplete?: (result: RenderAutoMemeClipResult) => void;
}

type ExportPresetId = "tiktok_9x16" | "shorts_9x16" | "whop_9x16" | "clean_16x9";
type PickerCategory = "all" | "hype" | "funny" | "reaction" | "cinema" | "sfx";
type CaptionStyleId = "bold_hormozi" | "pop_impact" | "squad_color" | "clean_minimal";

interface ExportPresetConfig {
  id: ExportPresetId;
  label: string;
  aspect: "9:16" | "16:9";
  vertical9x16: boolean;
  whopMode: boolean;
  subtitle: string;
}

const EXPORT_PRESETS: ReadonlyArray<ExportPresetConfig> = [
  {
    id: "tiktok_9x16",
    label: "TikTok 9:16",
    aspect: "9:16",
    vertical9x16: true,
    whopMode: false,
    subtitle: "Vertical blur-bg · -14 LUFS",
  },
  {
    id: "shorts_9x16",
    label: "YouTube Shorts 9:16",
    aspect: "9:16",
    vertical9x16: true,
    whopMode: false,
    subtitle: "High-retention vertical · 60fps",
  },
  {
    id: "whop_9x16",
    label: "Whop Campaign 9:16",
    aspect: "9:16",
    vertical9x16: true,
    whopMode: true,
    subtitle: "Transformative edit · Whop ready",
  },
  {
    id: "clean_16x9",
    label: "16:9 Clean",
    aspect: "16:9",
    vertical9x16: false,
    whopMode: false,
    subtitle: "Widescreen YouTube / Discord",
  },
];

const CAPTION_STYLES: ReadonlyArray<{ id: CaptionStyleId; label: string }> = [
  { id: "bold_hormozi", label: "Bold Hormozi" },
  { id: "pop_impact", label: "Pop Impact" },
  { id: "squad_color", label: "Squad Color" },
  { id: "clean_minimal", label: "Clean Minimal" },
];

const PICKER_PILLS: ReadonlyArray<{ id: PickerCategory; label: string }> = [
  { id: "all", label: "All Memes" },
  { id: "hype", label: "Hype & Clutch" },
  { id: "funny", label: "Funny & Fail" },
  { id: "reaction", label: "Reaction" },
  { id: "cinema", label: "Cinema" },
  { id: "sfx", label: "SFX Soundboard" },
];

const ACCENT_BORDER: Record<string, string> = {
  emerald: "border-emerald-500/40 bg-emerald-500/10 text-emerald-300",
  amber: "border-amber-500/40 bg-amber-500/10 text-amber-300",
  rose: "border-rose-500/40 bg-rose-500/10 text-rose-300",
  sky: "border-sky-500/40 bg-sky-500/10 text-sky-300",
  violet: "border-violet-500/40 bg-violet-500/10 text-violet-300",
};

function clamp(val: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, val));
}

function formatSec(sec: number): string {
  if (!Number.isFinite(sec) || sec < 0) return "0.0s";
  return `${sec.toFixed(1)}s`;
}

function deriveClipDurationS(clip: Clip): number {
  const fromField = clip.duration_ms ?? clip.end_time_ms - clip.start_time_ms;
  if (typeof fromField === "number" && Number.isFinite(fromField) && fromField > 1000) {
    return Math.max(4, Math.min(180, Number((fromField / 1000).toFixed(1))));
  }
  return 24;
}

function computeWhopFootprintScore(
  plan: AutoMemePlan,
  burnCaptions: boolean,
  vertical9x16: boolean
): number {
  let score = 15;
  if (plan.hook_banner && plan.hook_banner.text.trim().length > 0) score += 18;
  if (burnCaptions) score += 22;
  if (plan.meme_overlays.length >= 1) score += 16;
  if (plan.meme_overlays.length >= 2) score += 6;
  if (plan.sfx_cues.length >= 1) score += 10;
  if (plan.sfx_cues.length >= 2) score += 5;
  if (vertical9x16) score += 8;
  return clamp(Math.round(score), 0, 100);
}

function buildInitialPlan(clip: Clip): AutoMemePlan {
  const durationS = deriveClipDurationS(clip);
  const peakS = Number((durationS * 0.52).toFixed(1));
  return {
    peak_s: peakS,
    duration_s: durationS,
    hook_banner: {
      text: clip.title?.trim() ? clip.title.trim().toUpperCase().slice(0, 34) : "WAIT FOR THE PEAK...",
      start_s: 0.2,
      end_s: Math.min(2.6, Number((durationS * 0.25).toFixed(1))),
      style: "hook_pill",
    },
    meme_overlays: [],
    sfx_cues: [],
    caption_style: "bold_hormozi",
    vertical_9x16: true,
    whop_footprint_score: 63,
    preset: "viral_meme",
    mood: "auto",
  };
}

function parseTranscriptSegments(
  raw: string | null | undefined
): Array<{ start: number; end: number; text: string }> | null {
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as unknown;
    if (!Array.isArray(parsed)) return null;
    const valid = parsed
      .map((item) => {
        if (!item || typeof item !== "object") return null;
        const rec = item as Record<string, unknown>;
        const start = Number(rec.start ?? rec.start_s ?? 0);
        const end = Number(rec.end ?? rec.end_s ?? start + 1.5);
        const text = String(rec.text ?? "").trim();
        if (!text || !Number.isFinite(start) || !Number.isFinite(end)) return null;
        return { start, end, text };
      })
      .filter((x): x is { start: number; end: number; text: string } => x !== null);
    return valid.length > 0 ? valid : null;
  } catch {
    return null;
  }
}

export function TopDownClipStudio({
  clip,
  allClips,
  onSelectClip,
  onClose,
  onRenderComplete,
}: TopDownClipStudioProps) {
  const navigate = useNavigate();

  const [templates, setTemplates] = useState<MemeTemplateItem[]>(DEFAULT_TRENDING_MEME_TEMPLATES);
  const [sfxPack, setSfxPack] = useState<MemeSfxItem[]>(DEFAULT_TRENDING_SFX_PACK);
  const [catalogSource, setCatalogSource] = useState<string>("bundled");

  const [plan, setPlan] = useState<AutoMemePlan>(() => buildInitialPlan(clip));
  const [playheadS, setPlayheadS] = useState<number>(() => buildInitialPlan(clip).peak_s);
  const [exportPreset, setExportPreset] = useState<ExportPresetId>("whop_9x16");
  const [burnCaptions, setBurnCaptions] = useState<boolean>(true);
  const [normalizeLufs, setNormalizeLufs] = useState<boolean>(true);
  const [autoMood, setAutoMood] = useState<string>("auto");
  const [pickerCategory, setPickerCategory] = useState<PickerCategory>("all");
  const [pickerQuery, setPickerQuery] = useState<string>("");

  const [selectedOverlayIdx, setSelectedOverlayIdx] = useState<number | null>(null);
  const [selectedSfxIdx, setSelectedSfxIdx] = useState<number | null>(null);

  const [planning, setPlanning] = useState<boolean>(false);
  const [rendering, setRendering] = useState<boolean>(false);
  const [renderProgress, setRenderProgress] = useState<number>(0);
  const [renderResult, setRenderResult] = useState<RenderAutoMemeClipResult | null>(null);
  const [copiedPath, setCopiedPath] = useState<boolean>(false);

  // Reset timeline state cleanly whenever the active clip switches
  useEffect(() => {
    const fresh = buildInitialPlan(clip);
    setPlan(fresh);
    setPlayheadS(fresh.peak_s);
    setSelectedOverlayIdx(null);
    setSelectedSfxIdx(null);
    setRenderResult(null);
    setRenderProgress(0);
  }, [clip.id]);

  // Load live + bundled trending meme & soundboard catalog
  useEffect(() => {
    let active = true;
    getTrendingMemeCatalog()
      .then((catalog) => {
        if (!active) return;
        const rawTemplates = catalog?.templates ?? catalog?.meme_templates;
        if (Array.isArray(rawTemplates) && rawTemplates.length > 0) {
          setTemplates(
            rawTemplates.map((t) => ({
              ...t,
              default_text: t.default_text || t.hook_text || t.name.toUpperCase(),
            }))
          );
        }
        const rawSfx = catalog?.sfx ?? catalog?.sfx_pack;
        if (Array.isArray(rawSfx) && rawSfx.length > 0) {
          setSfxPack(rawSfx);
        }
        if (catalog?.source) {
          setCatalogSource(catalog.source);
        }
      })
      .catch(() => {
        // Keep bundled defaults cleanly
      });
    return () => {
      active = false;
    };
  }, []);

  const activePresetConfig = useMemo(
    () => EXPORT_PRESETS.find((p) => p.id === exportPreset) ?? EXPORT_PRESETS[2],
    [exportPreset]
  );

  const liveWhopScore = useMemo(() => {
    const computed = computeWhopFootprintScore(plan, burnCaptions, activePresetConfig.vertical9x16);
    if (plan.meme_overlays.length > 0 || plan.sfx_cues.length > 0) {
      return Math.max(computed, Math.min(100, plan.whop_footprint_score || computed));
    }
    return computed;
  }, [plan, burnCaptions, activePresetConfig.vertical9x16]);

  const whopScoreTone =
    liveWhopScore >= 80
      ? "border-emerald-500/45 bg-emerald-500/15 text-emerald-300"
      : liveWhopScore >= 60
        ? "border-amber-500/45 bg-amber-500/15 text-amber-300"
        : "border-rose-500/45 bg-rose-500/15 text-rose-300";

  const durationS = Math.max(4, plan.duration_s || deriveClipDurationS(clip));
  const peakPct = clamp((plan.peak_s / durationS) * 100, 4, 96);
  const playheadPct = clamp((playheadS / durationS) * 100, 0, 100);

  const rulerTicks = useMemo(() => {
    const count = 5;
    return Array.from({ length: count + 1 }, (_, i) => Number(((durationS / count) * i).toFixed(1)));
  }, [durationS]);

  const filteredTemplates = useMemo(() => {
    const q = pickerQuery.trim().toLowerCase();
    return templates.filter((t) => {
      if (pickerCategory !== "all" && pickerCategory !== "sfx" && t.category.toLowerCase() !== pickerCategory) {
        return false;
      }
      if (!q) return true;
      return (
        t.name.toLowerCase().includes(q) ||
        t.default_text.toLowerCase().includes(q) ||
        t.category.toLowerCase().includes(q)
      );
    });
  }, [templates, pickerCategory, pickerQuery]);

  const filteredSfx = useMemo(() => {
    const q = pickerQuery.trim().toLowerCase();
    return sfxPack.filter((s) => {
      if (!q) return true;
      return (
        s.name.toLowerCase().includes(q) ||
        s.category.toLowerCase().includes(q) ||
        (s.description ?? "").toLowerCase().includes(q)
      );
    });
  }, [sfxPack, pickerQuery]);

  const handleAutoGenerate = useCallback(async () => {
    if (planning) return;
    setPlanning(true);
    setRenderResult(null);
    try {
      const videoPath = clip.edited_clip_path || clip.clip_path || clip.source_video;
      const generated = await autoPlanClipMemes({
        videoPath,
        startMs: clip.clip_path ? 0 : clip.start_time_ms,
        endMs: clip.clip_path ? clip.duration_ms ?? null : clip.end_time_ms,
        mood: autoMood,
        gameId: clip.game_id ?? "generic",
        transcript: clip.transcript ?? "",
        preset: activePresetConfig.whopMode ? "whop_transformative" : "viral_meme",
        whopMode: activePresetConfig.whopMode,
      });

      const normalizedOverlays: MemeOverlayItem[] = (generated.meme_overlays ?? []).map((ov, idx) => ({
        ...ov,
        id: ov.id || `ov-${Date.now()}-${idx}`,
      }));
      const normalizedSfx: MemeSfxCue[] = (generated.sfx_cues ?? []).map((cue, idx) => ({
        ...cue,
        id: cue.id || `sfx-${Date.now()}-${idx}`,
      }));

      const nextPlan: AutoMemePlan = {
        ...generated,
        duration_s: generated.duration_s > 0 ? generated.duration_s : durationS,
        peak_s:
          typeof generated.peak_s === "number" && Number.isFinite(generated.peak_s)
            ? clamp(generated.peak_s, 0.5, Math.max(1, (generated.duration_s || durationS) - 0.5))
            : plan.peak_s,
        meme_overlays: normalizedOverlays,
        sfx_cues: normalizedSfx,
        vertical_9x16: activePresetConfig.vertical9x16,
      };
      setPlan(nextPlan);
      setPlayheadS(nextPlan.peak_s);
      setSelectedOverlayIdx(normalizedOverlays.length > 0 ? 0 : null);
      setSelectedSfxIdx(null);
      toast.success(
        `Synced ${normalizedOverlays.length} meme overlay${normalizedOverlays.length === 1 ? "" : "s"} & ${normalizedSfx.length} SFX cue${normalizedSfx.length === 1 ? "" : "s"} to peak (${formatSec(nextPlan.peak_s)})`
      );
    } catch (e) {
      toast.error(`Auto-Meme planner failed: ${e}`);
    } finally {
      setPlanning(false);
    }
  }, [planning, clip, autoMood, activePresetConfig, durationS, plan.peak_s]);

  const handleAddTemplate = useCallback(
    (tpl: MemeTemplateItem) => {
      const dur = tpl.duration_s ?? 1.8;
      const anchor =
        tpl.default_timing === "start"
          ? 0.4
          : tpl.default_timing === "end"
            ? Math.max(0.5, durationS - dur - 0.3)
            : clamp(playheadS, 0.3, Math.max(0.5, durationS - dur));
      const startS = Number(anchor.toFixed(1));
      const endS = Number(Math.min(durationS, startS + dur).toFixed(1));

      const newOverlay: MemeOverlayItem = {
        id: `ov-${tpl.id}-${Date.now()}`,
        template_id: tpl.id,
        text: tpl.default_text || tpl.name.toUpperCase(),
        position: tpl.position ?? "top",
        start_s: startS,
        end_s: endS,
        style: tpl.style ?? "impact_punch",
      };

      const pairedSfxId = tpl.recommended_sfx;
      const shouldAddPairedSfx =
        Boolean(pairedSfxId) &&
        !plan.sfx_cues.some(
          (c) => c.sfx_id === pairedSfxId && Math.abs(c.timestamp_s - startS) < 0.4
        );

      setPlan((prev) => {
        const nextOverlays = [...prev.meme_overlays, newOverlay];
        const nextSfx = shouldAddPairedSfx && pairedSfxId
          ? [
              ...prev.sfx_cues,
              {
                id: `sfx-${pairedSfxId}-${Date.now()}`,
                sfx_id: pairedSfxId,
                timestamp_s: startS,
                volume_db: -5,
                label: sfxPack.find((s) => s.id === pairedSfxId)?.name ?? pairedSfxId,
              },
            ]
          : prev.sfx_cues;
        return {
          ...prev,
          meme_overlays: nextOverlays,
          sfx_cues: nextSfx,
          whop_footprint_score: computeWhopFootprintScore(
            { ...prev, meme_overlays: nextOverlays, sfx_cues: nextSfx },
            burnCaptions,
            activePresetConfig.vertical9x16
          ),
        };
      });
      setSelectedOverlayIdx(plan.meme_overlays.length);
      setSelectedSfxIdx(null);
      toast.success(
        `Added "${tpl.name}" at ${formatSec(startS)}${shouldAddPairedSfx ? " + paired SFX" : ""}`
      );
    },
    [durationS, playheadS, plan.sfx_cues, plan.meme_overlays.length, sfxPack, burnCaptions, activePresetConfig.vertical9x16]
  );

  const handleAddSfx = useCallback(
    (sfx: MemeSfxItem) => {
      const ts = Number(clamp(playheadS, 0.1, Math.max(0.2, durationS - 0.2)).toFixed(1));
      const newCue: MemeSfxCue = {
        id: `sfx-${sfx.id}-${Date.now()}`,
        sfx_id: sfx.id,
        timestamp_s: ts,
        volume_db: sfx.default_volume_db ?? -5,
        label: sfx.name,
      };
      setPlan((prev) => {
        const nextSfx = [...prev.sfx_cues, newCue];
        return {
          ...prev,
          sfx_cues: nextSfx,
          whop_footprint_score: computeWhopFootprintScore(
            { ...prev, sfx_cues: nextSfx },
            burnCaptions,
            activePresetConfig.vertical9x16
          ),
        };
      });
      setSelectedSfxIdx(plan.sfx_cues.length);
      setSelectedOverlayIdx(null);
      toast.success(`Dropped SFX "${sfx.name}" at ${formatSec(ts)}`);
    },
    [playheadS, durationS, plan.sfx_cues.length, burnCaptions, activePresetConfig.vertical9x16]
  );

  const handleRemoveOverlay = (idx: number) => {
    setPlan((prev) => {
      const nextOverlays = prev.meme_overlays.filter((_, i) => i !== idx);
      return {
        ...prev,
        meme_overlays: nextOverlays,
        whop_footprint_score: computeWhopFootprintScore(
          { ...prev, meme_overlays: nextOverlays },
          burnCaptions,
          activePresetConfig.vertical9x16
        ),
      };
    });
    setSelectedOverlayIdx(null);
  };

  const handleRemoveSfx = (idx: number) => {
    setPlan((prev) => {
      const nextSfx = prev.sfx_cues.filter((_, i) => i !== idx);
      return {
        ...prev,
        sfx_cues: nextSfx,
        whop_footprint_score: computeWhopFootprintScore(
          { ...prev, sfx_cues: nextSfx },
          burnCaptions,
          activePresetConfig.vertical9x16
        ),
      };
    });
    setSelectedSfxIdx(null);
  };

  const handleRenderAndSave = useCallback(async () => {
    if (rendering) return;
    setRendering(true);
    setRenderProgress(18);
    setRenderResult(null);

    const progressTimer = window.setInterval(() => {
      setRenderProgress((prev) => (prev < 86 ? prev + 11 : prev));
    }, 280);

    try {
      const videoPath = clip.edited_clip_path || clip.clip_path || clip.source_video;
      const finalPlan: AutoMemePlan = {
        ...plan,
        vertical_9x16: activePresetConfig.vertical9x16,
        whop_footprint_score: liveWhopScore,
      };
      const captionSegments = parseTranscriptSegments(clip.transcript_segments);
      const res = await renderAutoMemeClip({
        videoPath,
        outputPath: null,
        plan: finalPlan,
        burnCaptions,
        captionSegments,
        vertical9x16: activePresetConfig.vertical9x16,
        normalizeLufs,
      });
      setRenderProgress(100);
      setRenderResult(res);
      toast.success(`Rendered Auto-Meme clip (${activePresetConfig.label})!`);
      onRenderComplete?.(res);
    } catch (e) {
      setRenderProgress(0);
      toast.error(`Render failed: ${e}`);
    } finally {
      window.clearInterval(progressTimer);
      setRendering(false);
    }
  }, [
    rendering,
    clip,
    plan,
    activePresetConfig,
    liveWhopScore,
    burnCaptions,
    normalizeLufs,
    onRenderComplete,
  ]);

  const handleCopyOutputPath = async () => {
    if (!renderResult?.output_path) return;
    try {
      await navigator.clipboard.writeText(renderResult.output_path);
      setCopiedPath(true);
      toast.success("Copied saved video path");
      window.setTimeout(() => setCopiedPath(false), 1800);
    } catch {
      toast.info(renderResult.output_path);
    }
  };

  const activeOverlay =
    selectedOverlayIdx !== null ? plan.meme_overlays[selectedOverlayIdx] ?? null : null;
  const activeSfx =
    selectedSfxIdx !== null ? plan.sfx_cues[selectedSfxIdx] ?? null : null;

  return (
    <Card
      data-testid="top-down-clip-studio"
      className="border-primary/35 bg-card/95 shadow-lg overflow-hidden"
    >
      {/* Top Studio Header Bar */}
      <div className="flex items-center justify-between gap-3 flex-wrap px-4 py-3 border-b border-border/60 bg-gradient-to-r from-primary/10 via-card to-violet-500/10">
        <div className="flex items-center gap-2.5 min-w-0">
          <div className="h-8 w-8 rounded-lg bg-primary/15 border border-primary/40 flex items-center justify-center shrink-0">
            <Sparkles className="h-4 w-4 text-primary" />
          </div>
          <div className="min-w-0">
            <div className="flex items-center gap-2 flex-wrap">
              <h3 className="text-sm font-bold tracking-tight truncate">
                Top-Down Clip &amp; Auto-Meme Studio
              </h3>
              <Badge variant="outline" className="text-[10px] uppercase tracking-wider border-primary/40 text-primary">
                {clip.game_id ?? "gaming"}
              </Badge>
              <Badge variant="secondary" className="text-[10px] tabular-nums">
                {formatSec(durationS)}
              </Badge>
            </div>
            <p className="text-xs text-muted-foreground truncate">
              {clip.title || "Untitled Clip"} · Peak detected at{" "}
              <span className="text-foreground font-medium tabular-nums">{formatSec(plan.peak_s)}</span>
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2 flex-wrap">
          {/* Live Whop Transformative Footprint Score Badge */}
          <div
            data-testid="whop-footprint-badge"
            className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-semibold tabular-nums ${whopScoreTone}`}
            title="Whop Content Rewards transformative edit footprint (Hook + Captions + Memes + SFX + 9:16)"
          >
            <ShieldCheck className="h-3.5 w-3.5" />
            <span>Whop Footprint: {liveWhopScore}/100</span>
          </div>

          <Button
            type="button"
            variant="outline"
            size="sm"
            className="h-7 px-2.5 text-xs gap-1"
            onClick={() => navigate(`/editor?clipId=${clip.id}`)}
          >
            <ExternalLink className="h-3 w-3" />
            Full Editor
          </Button>

          {onClose && (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              aria-label="Close Top-Down Studio"
              className="h-7 w-7 p-0 text-muted-foreground hover:text-foreground"
              onClick={onClose}
            >
              <X className="h-4 w-4" />
            </Button>
          )}
        </div>
      </div>

      <CardContent className="p-4 space-y-4">
        {/* Optional Quick Clip Switcher Strip when multiple clips are available */}
        {allClips && allClips.length > 1 && onSelectClip && (
          <div className="flex items-center gap-1.5 overflow-x-auto pb-1">
            <span className="text-[11px] font-medium text-muted-foreground shrink-0 mr-1">
              Active Clip:
            </span>
            {allClips.slice(0, 12).map((c) => {
              const isCurrent = c.id === clip.id;
              return (
                <button
                  key={c.id}
                  type="button"
                  onClick={() => onSelectClip(c)}
                  className={`shrink-0 rounded-md border px-2.5 py-1 text-xs transition-all cursor-pointer max-w-[200px] truncate ${
                    isCurrent
                      ? "border-primary bg-primary/15 text-foreground font-medium"
                      : "border-border/60 bg-background/60 text-muted-foreground hover:text-foreground hover:border-border"
                  }`}
                >
                  {c.title || "Untitled Clip"}
                </button>
              );
            })}
          </div>
        )}

        {/* 1-Click Auto-Generate Viral Memes & Sounds Hero Control Row */}
        <div className="flex items-center justify-between gap-3 flex-wrap rounded-xl border border-primary/30 bg-background/75 p-3">
          <div className="flex items-center gap-2.5 flex-wrap">
            <Button
              type="button"
              data-testid="auto-generate-memes-btn"
              disabled={planning}
              onClick={handleAutoGenerate}
              className="gap-2 font-semibold shadow-sm"
            >
              {planning ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <Wand2 className="h-4 w-4" />
              )}
              {planning ? "Syncing Memes & SFX..." : "Auto-Generate Viral Memes & Sounds"}
            </Button>

            <select
              aria-label="Auto-Meme Mood Style"
              className="text-xs bg-muted border border-border rounded-md px-2.5 py-1.5"
              value={autoMood}
              onChange={(e) => setAutoMood(e.target.value)}
            >
              <option value="auto">Mood: Auto-Detect</option>
              <option value="viral">Mood: Viral Hype</option>
              <option value="skill">Mood: Clutch Skill</option>
              <option value="funny">Mood: Funny / Fail</option>
              <option value="montage">Mood: Cinematic</option>
            </select>

            <label className="flex items-center gap-1.5 text-xs text-muted-foreground cursor-pointer select-none">
              <input
                type="checkbox"
                checked={burnCaptions}
                onChange={(e) => setBurnCaptions(e.target.checked)}
                className="accent-primary"
              />
              <span>Burn Captions</span>
            </label>

            <label className="flex items-center gap-1.5 text-xs text-muted-foreground cursor-pointer select-none">
              <input
                type="checkbox"
                checked={normalizeLufs}
                onChange={(e) => setNormalizeLufs(e.target.checked)}
                className="accent-primary"
              />
              <span>-14 LUFS</span>
            </label>
          </div>

          <div className="flex items-center gap-2 text-[11px] text-muted-foreground tabular-nums">
            <span>
              <strong className="text-foreground">{plan.meme_overlays.length}</strong> memes
            </span>
            <span>·</span>
            <span>
              <strong className="text-foreground">{plan.sfx_cues.length}</strong> SFX cues
            </span>
            <span>·</span>
            <span className="capitalize">Catalog: {catalogSource.replace(/_/g, " ")}</span>
          </div>
        </div>

        {/* Top-Down Visual Timeline Strip */}
        <div
          data-testid="top-down-timeline"
          className="rounded-xl border border-border/75 bg-background/85 overflow-hidden"
        >
          {/* Timeline Ruler */}
          <div className="grid grid-cols-[138px_1fr] border-b border-border/60 bg-muted/30">
            <div className="px-3 py-2 text-[10px] font-semibold uppercase tracking-wider text-muted-foreground flex items-center gap-1.5 border-r border-border/60">
              <Layers className="h-3 w-3 text-primary" />
              Top-Down Tracks
            </div>
            <div
              className="relative h-8 px-2 flex items-center justify-between text-[10px] text-muted-foreground tabular-nums select-none cursor-crosshair"
              title="Click timeline ruler to move drop playhead"
              onClick={(e) => {
                const rect = e.currentTarget.getBoundingClientRect();
                const ratio = clamp((e.clientX - rect.left) / Math.max(1, rect.width), 0, 1);
                setPlayheadS(Number((ratio * durationS).toFixed(1)));
              }}
            >
              {rulerTicks.map((t) => (
                <span key={t}>{formatSec(t)}</span>
              ))}
              {/* Peak Badge Indicator */}
              <div
                className="absolute top-0.5 -translate-x-1/2 pointer-events-none"
                style={{ left: `${peakPct}%` }}
              >
                <span className="inline-flex items-center gap-0.5 rounded bg-amber-500/20 border border-amber-400/60 px-1.5 py-0 text-[9px] font-bold text-amber-300">
                  <Flame className="h-2.5 w-2.5" />
                  PEAK {formatSec(plan.peak_s)}
                </span>
              </div>
              {/* Playhead Caret */}
              <div
                className="absolute bottom-0 top-0 w-0.5 bg-primary/90 pointer-events-none"
                style={{ left: `${playheadPct}%` }}
              />
            </div>
          </div>

          {/* 5 Visual Track Lanes */}
          <div className="divide-y divide-border/50 relative">
            {/* Lane 1: Video + Hook */}
            <div className="grid grid-cols-[138px_1fr] min-h-[42px]">
              <div className="px-3 py-2 flex items-center gap-1.5 text-xs font-medium border-r border-border/60 bg-card/40">
                <Film className="h-3.5 w-3.5 text-emerald-400 shrink-0" />
                <span className="truncate">Video + Hook</span>
              </div>
              <div className="relative p-1.5 flex items-center">
                <div className="w-full h-7 rounded-md bg-emerald-500/10 border border-emerald-500/30 relative overflow-hidden">
                  {plan.hook_banner && (
                    <div
                      className="absolute top-0.5 bottom-0.5 rounded bg-emerald-500/30 border border-emerald-400/60 px-2 flex items-center text-[10px] font-semibold text-emerald-200 truncate"
                      style={{
                        left: `${clamp((plan.hook_banner.start_s / durationS) * 100, 0, 85)}%`,
                        width: `${clamp(((plan.hook_banner.end_s - plan.hook_banner.start_s) / durationS) * 100, 14, 48)}%`,
                      }}
                      title={`Hook Banner: ${plan.hook_banner.text}`}
                    >
                      HOOK: {plan.hook_banner.text}
                    </div>
                  )}
                  <div
                    className="absolute inset-y-0 w-0.5 bg-amber-400/75"
                    style={{ left: `${peakPct}%` }}
                  />
                  <div
                    className="absolute inset-y-0 w-0.5 bg-primary/70"
                    style={{ left: `${playheadPct}%` }}
                  />
                </div>
              </div>
            </div>

            {/* Lane 2: Captions */}
            <div className="grid grid-cols-[138px_1fr] min-h-[40px]">
              <div className="px-3 py-2 flex items-center gap-1.5 text-xs font-medium border-r border-border/60 bg-card/40">
                <Subtitles className="h-3.5 w-3.5 text-sky-400 shrink-0" />
                <span className="truncate">Captions</span>
              </div>
              <div className="relative p-1.5 flex items-center gap-2">
                <div
                  className={`flex-1 h-6 rounded-md border px-2 flex items-center justify-between text-[11px] relative overflow-hidden ${
                    burnCaptions
                      ? "bg-sky-500/12 border-sky-500/35 text-sky-200"
                      : "bg-muted/30 border-border/50 text-muted-foreground"
                  }`}
                >
                  <span className="truncate">
                    {burnCaptions
                      ? clip.transcript
                        ? `"${clip.transcript.slice(0, 72)}"`
                        : "Auto-synced kinetic word captions"
                      : "Captions muted for export"}
                  </span>
                  <select
                    aria-label="Caption Style"
                    value={plan.caption_style}
                    onChange={(e) =>
                      setPlan((prev) => ({ ...prev, caption_style: e.target.value }))
                    }
                    className="ml-2 bg-background/80 border border-border/70 rounded px-1.5 py-0.5 text-[10px] text-foreground shrink-0"
                  >
                    {CAPTION_STYLES.map((st) => (
                      <option key={st.id} value={st.id}>
                        {st.label}
                      </option>
                    ))}
                  </select>
                </div>
              </div>
            </div>

            {/* Lane 3: Meme Overlay */}
            <div className="grid grid-cols-[138px_1fr] min-h-[44px]">
              <div className="px-3 py-2 flex items-center gap-1.5 text-xs font-medium border-r border-border/60 bg-card/40">
                <Sparkles className="h-3.5 w-3.5 text-violet-400 shrink-0" />
                <span className="truncate">Meme Overlay</span>
              </div>
              <div className="relative p-1.5 flex items-center">
                <div className="w-full h-7 rounded-md bg-muted/20 border border-border/50 relative overflow-hidden">
                  {plan.meme_overlays.length === 0 ? (
                    <div className="h-full flex items-center px-2.5 text-[11px] text-muted-foreground">
                      Click &ldquo;Auto-Generate&rdquo; or pick a meme card below to place on peak
                    </div>
                  ) : (
                    plan.meme_overlays.map((ov, idx) => {
                      const left = clamp((ov.start_s / durationS) * 100, 0, 90);
                      const width = clamp(((ov.end_s - ov.start_s) / durationS) * 100, 12, 100 - left);
                      const isSel = selectedOverlayIdx === idx;
                      return (
                        <button
                          key={ov.id ?? `${ov.template_id}-${idx}`}
                          type="button"
                          onClick={() => {
                            setSelectedOverlayIdx(idx);
                            setSelectedSfxIdx(null);
                          }}
                          style={{ left: `${left}%`, width: `${width}%` }}
                          className={`absolute top-0.5 bottom-0.5 rounded px-2 text-[10px] font-semibold truncate text-left transition-all cursor-pointer border ${
                            isSel
                              ? "bg-violet-500/40 border-violet-300 text-white ring-1 ring-violet-400"
                              : "bg-violet-500/25 border-violet-400/50 text-violet-200 hover:bg-violet-500/35"
                          }`}
                          title={`${ov.text} (${formatSec(ov.start_s)}–${formatSec(ov.end_s)})`}
                        >
                          {ov.text}
                        </button>
                      );
                    })
                  )}
                  <div
                    className="absolute inset-y-0 w-0.5 bg-amber-400/75 pointer-events-none"
                    style={{ left: `${peakPct}%` }}
                  />
                  <div
                    className="absolute inset-y-0 w-0.5 bg-primary/70 pointer-events-none"
                    style={{ left: `${playheadPct}%` }}
                  />
                </div>
              </div>
            </div>

            {/* Lane 4: SFX / Soundboard */}
            <div className="grid grid-cols-[138px_1fr] min-h-[42px]">
              <div className="px-3 py-2 flex items-center gap-1.5 text-xs font-medium border-r border-border/60 bg-card/40">
                <Volume2 className="h-3.5 w-3.5 text-amber-400 shrink-0" />
                <span className="truncate">SFX / Soundboard</span>
              </div>
              <div className="relative p-1.5 flex items-center">
                <div className="w-full h-7 rounded-md bg-muted/20 border border-border/50 relative overflow-hidden">
                  {plan.sfx_cues.length === 0 ? (
                    <div className="h-full flex items-center px-2.5 text-[11px] text-muted-foreground">
                      No SFX cues yet — click any Soundboard pad below to drop at {formatSec(playheadS)}
                    </div>
                  ) : (
                    plan.sfx_cues.map((cue, idx) => {
                      const left = clamp((cue.timestamp_s / durationS) * 100, 1, 88);
                      const isSel = selectedSfxIdx === idx;
                      const label =
                        cue.label ||
                        sfxPack.find((s) => s.id === cue.sfx_id)?.name ||
                        cue.sfx_id;
                      return (
                        <button
                          key={cue.id ?? `${cue.sfx_id}-${idx}`}
                          type="button"
                          onClick={() => {
                            setSelectedSfxIdx(idx);
                            setSelectedOverlayIdx(null);
                          }}
                          style={{ left: `${left}%` }}
                          className={`absolute top-0.5 bottom-0.5 rounded px-1.5 text-[10px] font-semibold whitespace-nowrap flex items-center gap-1 border transition-all cursor-pointer ${
                            isSel
                              ? "bg-amber-500/40 border-amber-300 text-white ring-1 ring-amber-400"
                              : "bg-amber-500/20 border-amber-400/55 text-amber-200 hover:bg-amber-500/35"
                          }`}
                          title={`${label} @ ${formatSec(cue.timestamp_s)} (${cue.volume_db} dB)`}
                        >
                          <Zap className="h-2.5 w-2.5 shrink-0" />
                          <span>{label}</span>
                        </button>
                      );
                    })
                  )}
                  <div
                    className="absolute inset-y-0 w-0.5 bg-amber-400/75 pointer-events-none"
                    style={{ left: `${peakPct}%` }}
                  />
                  <div
                    className="absolute inset-y-0 w-0.5 bg-primary/70 pointer-events-none"
                    style={{ left: `${playheadPct}%` }}
                  />
                </div>
              </div>
            </div>

            {/* Lane 5: Whop 9:16 */}
            <div className="grid grid-cols-[138px_1fr] min-h-[40px]">
              <div className="px-3 py-2 flex items-center gap-1.5 text-xs font-medium border-r border-border/60 bg-card/40">
                <ShieldCheck className="h-3.5 w-3.5 text-teal-400 shrink-0" />
                <span className="truncate">Whop 9:16</span>
              </div>
              <div className="p-1.5 flex items-center justify-between gap-2 flex-wrap">
                <div className="flex items-center gap-2 flex-wrap text-[11px]">
                  <Badge
                    variant="outline"
                    className={
                      activePresetConfig.vertical9x16
                        ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-300 text-[10px]"
                        : "border-border text-muted-foreground text-[10px]"
                    }
                  >
                    {activePresetConfig.aspect} {activePresetConfig.vertical9x16 ? "Vertical Blur-BG" : "Widescreen"}
                  </Badge>
                  <Badge variant="outline" className="text-[10px] border-border/70">
                    {normalizeLufs ? "-14 LUFS Normalized" : "Raw Gain"}
                  </Badge>
                  <span className="text-muted-foreground">
                    {liveWhopScore >= 80
                      ? "Passes Whop transformative edit threshold"
                      : "Add 1+ meme & SFX for Whop 80+ score"}
                  </span>
                </div>
                <span className="text-[10px] text-muted-foreground tabular-nums">
                  Drop Playhead: <strong className="text-foreground">{formatSec(playheadS)}</strong>
                </span>
              </div>
            </div>
          </div>
        </div>

        {/* Selected Timeline Item Inline Inspector */}
        {activeOverlay && selectedOverlayIdx !== null && (
          <div className="rounded-lg border border-violet-500/40 bg-violet-500/5 px-3 py-2 flex items-center gap-2.5 flex-wrap text-xs">
            <Badge variant="secondary" className="text-[10px] bg-violet-500/20 text-violet-200">
              Meme Inspector
            </Badge>
            <input
              type="text"
              aria-label="Meme Overlay Text"
              value={activeOverlay.text}
              onChange={(e) => {
                const val = e.target.value;
                setPlan((prev) => ({
                  ...prev,
                  meme_overlays: prev.meme_overlays.map((o, i) =>
                    i === selectedOverlayIdx ? { ...o, text: val } : o
                  ),
                }));
              }}
              className="bg-background border border-border rounded px-2 py-1 text-xs min-w-[160px] flex-1"
            />
            <select
              aria-label="Meme Position"
              value={activeOverlay.position}
              onChange={(e) => {
                const pos = e.target.value;
                setPlan((prev) => ({
                  ...prev,
                  meme_overlays: prev.meme_overlays.map((o, i) =>
                    i === selectedOverlayIdx ? { ...o, position: pos } : o
                  ),
                }));
              }}
              className="bg-background border border-border rounded px-2 py-1 text-xs"
            >
              <option value="top">Top</option>
              <option value="center">Center</option>
              <option value="bottom">Bottom</option>
            </select>
            <label className="flex items-center gap-1 text-[11px] tabular-nums">
              Start
              <input
                type="number"
                step={0.2}
                min={0}
                max={durationS}
                value={activeOverlay.start_s}
                onChange={(e) => {
                  const s = clamp(Number(e.target.value) || 0, 0, Math.max(0.2, durationS - 0.4));
                  setPlan((prev) => ({
                    ...prev,
                    meme_overlays: prev.meme_overlays.map((o, i) =>
                      i === selectedOverlayIdx
                        ? { ...o, start_s: s, end_s: Math.max(s + 0.5, o.end_s) }
                        : o
                    ),
                  }));
                }}
                className="w-16 bg-background border border-border rounded px-1.5 py-0.5 text-xs"
              />
            </label>
            <Button
              type="button"
              variant="destructive"
              size="sm"
              className="h-7 px-2 text-xs gap-1 ml-auto"
              onClick={() => handleRemoveOverlay(selectedOverlayIdx)}
            >
              <Trash2 className="h-3 w-3" />
              Remove
            </Button>
          </div>
        )}

        {activeSfx && selectedSfxIdx !== null && (
          <div className="rounded-lg border border-amber-500/40 bg-amber-500/5 px-3 py-2 flex items-center gap-2.5 flex-wrap text-xs">
            <Badge variant="secondary" className="text-[10px] bg-amber-500/20 text-amber-200">
              SFX Cue Inspector
            </Badge>
            <span className="font-semibold">{activeSfx.label || activeSfx.sfx_id}</span>
            <label className="flex items-center gap-1 text-[11px] tabular-nums">
              At (s)
              <input
                type="number"
                step={0.1}
                min={0}
                max={durationS}
                value={activeSfx.timestamp_s}
                onChange={(e) => {
                  const ts = clamp(Number(e.target.value) || 0, 0, durationS);
                  setPlan((prev) => ({
                    ...prev,
                    sfx_cues: prev.sfx_cues.map((c, i) =>
                      i === selectedSfxIdx ? { ...c, timestamp_s: ts } : c
                    ),
                  }));
                }}
                className="w-16 bg-background border border-border rounded px-1.5 py-0.5 text-xs"
              />
            </label>
            <label className="flex items-center gap-1 text-[11px] tabular-nums">
              Gain (dB)
              <input
                type="number"
                step={1}
                min={-24}
                max={3}
                value={activeSfx.volume_db}
                onChange={(e) => {
                  const db = clamp(Number(e.target.value) || -5, -24, 3);
                  setPlan((prev) => ({
                    ...prev,
                    sfx_cues: prev.sfx_cues.map((c, i) =>
                      i === selectedSfxIdx ? { ...c, volume_db: db } : c
                    ),
                  }));
                }}
                className="w-16 bg-background border border-border rounded px-1.5 py-0.5 text-xs"
              />
            </label>
            <Button
              type="button"
              variant="destructive"
              size="sm"
              className="h-7 px-2 text-xs gap-1 ml-auto"
              onClick={() => handleRemoveSfx(selectedSfxIdx)}
            >
              <Trash2 className="h-3 w-3" />
              Remove
            </Button>
          </div>
        )}

        {/* Trending Meme & Soundboard Picker */}
        <div className="space-y-3">
          <div className="flex items-center justify-between gap-2 flex-wrap">
            <div className="flex items-center gap-1.5 flex-wrap">
              {PICKER_PILLS.map((pill) => (
                <Button
                  key={pill.id}
                  type="button"
                  size="sm"
                  variant={pickerCategory === pill.id ? "default" : "outline"}
                  className="h-7 px-2.5 text-xs"
                  onClick={() => setPickerCategory(pill.id)}
                >
                  {pill.label}
                </Button>
              ))}
            </div>
            <input
              type="text"
              aria-label="Filter memes and SFX"
              placeholder="Search memes or SFX..."
              value={pickerQuery}
              onChange={(e) => setPickerQuery(e.target.value)}
              className="text-xs bg-muted border border-border rounded-md px-2.5 py-1.5 w-48"
            />
          </div>

          {/* Meme Template Cards */}
          {pickerCategory !== "sfx" && (
            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-2">
              {filteredTemplates.map((tpl) => {
                const accentCls = ACCENT_BORDER[tpl.accent ?? "violet"] ?? ACCENT_BORDER.violet;
                const placedCount = plan.meme_overlays.filter((o) => o.template_id === tpl.id).length;
                return (
                  <button
                    key={tpl.id}
                    type="button"
                    data-testid={`meme-template-card-${tpl.id}`}
                    onClick={() => handleAddTemplate(tpl)}
                    className="group text-left rounded-lg border border-border/65 bg-background/70 hover:bg-muted/50 hover:border-primary/45 p-2.5 transition-all cursor-pointer flex flex-col gap-1"
                  >
                    <div className="flex items-center justify-between gap-1.5">
                      <span className="text-xs font-semibold truncate group-hover:text-primary transition-colors">
                        {tpl.name}
                      </span>
                      <span className="inline-flex items-center gap-0.5 text-[10px] text-muted-foreground group-hover:text-primary shrink-0">
                        {placedCount > 0 ? (
                          <Badge variant="secondary" className="text-[9px] px-1 py-0 tabular-nums">
                            ×{placedCount}
                          </Badge>
                        ) : (
                          <Plus className="h-3 w-3" />
                        )}
                      </span>
                    </div>
                    <div className={`text-[10px] font-bold tracking-wide px-1.5 py-0.5 rounded border truncate ${accentCls}`}>
                      {tpl.default_text}
                    </div>
                    {tpl.description && (
                      <p className="text-[10px] text-muted-foreground line-clamp-1">
                        {tpl.description}
                      </p>
                    )}
                  </button>
                );
              })}
            </div>
          )}

          {/* Trending Procedural SFX Soundboard Row */}
          <div className="rounded-lg border border-border/60 bg-background/60 p-2.5 space-y-2">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5 text-xs font-semibold">
                <Music2 className="h-3.5 w-3.5 text-amber-400" />
                <span>Trending SFX Soundboard</span>
                <span className="text-[11px] font-normal text-muted-foreground">
                  (100% offline procedural audio · drops at {formatSec(playheadS)})
                </span>
              </div>
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-1.5">
              {filteredSfx.map((sfx) => {
                const count = plan.sfx_cues.filter((c) => c.sfx_id === sfx.id).length;
                return (
                  <button
                    key={sfx.id}
                    type="button"
                    data-testid={`sfx-pad-${sfx.id}`}
                    onClick={() => handleAddSfx(sfx)}
                    className="flex items-center justify-between gap-2 rounded-md border border-border/65 bg-card/80 hover:border-amber-400/60 hover:bg-amber-500/10 px-2.5 py-1.5 text-left transition-all cursor-pointer"
                  >
                    <div className="min-w-0">
                      <div className="text-xs font-medium truncate">{sfx.name}</div>
                      <div className="text-[10px] text-muted-foreground tabular-nums">
                        {sfx.duration_s.toFixed(1)}s · {sfx.category}
                      </div>
                    </div>
                    {count > 0 ? (
                      <Badge variant="secondary" className="text-[10px] bg-amber-500/20 text-amber-300 tabular-nums shrink-0">
                        ×{count}
                      </Badge>
                    ) : (
                      <Volume2 className="h-3.5 w-3.5 text-amber-400/80 shrink-0" />
                    )}
                  </button>
                );
              })}
            </div>
          </div>
        </div>

        {/* Export Preset Selector + 1-Click Render & Save Bar */}
        <div className="rounded-xl border border-border/75 bg-background/80 p-3 space-y-3">
          <div className="flex items-center justify-between gap-2 flex-wrap">
            <span className="text-xs font-semibold flex items-center gap-1.5">
              <Clapperboard className="h-3.5 w-3.5 text-primary" />
              Export Preset
            </span>
            {activePresetConfig.whopMode && (
              <Badge
                data-testid="whop-preset-compliance-badge"
                variant="outline"
                className={`text-[11px] gap-1 ${
                  liveWhopScore >= 80
                    ? "border-emerald-500/50 bg-emerald-500/15 text-emerald-300"
                    : "border-amber-500/50 bg-amber-500/15 text-amber-300"
                }`}
              >
                <ShieldCheck className="h-3 w-3" />
                {liveWhopScore >= 80
                  ? "Whop Content Rewards Compliant"
                  : "Needs Meme/SFX for Whop Compliance"}
              </Badge>
            )}
          </div>

          <div className="grid grid-cols-2 lg:grid-cols-4 gap-2">
            {EXPORT_PRESETS.map((preset) => {
              const active = exportPreset === preset.id;
              return (
                <button
                  key={preset.id}
                  type="button"
                  data-testid={`export-preset-${preset.id}`}
                  onClick={() => {
                    setExportPreset(preset.id);
                    setPlan((prev) => ({
                      ...prev,
                      vertical_9x16: preset.vertical9x16,
                    }));
                  }}
                  className={`rounded-lg border p-2.5 text-left transition-all cursor-pointer ${
                    active
                      ? "border-primary bg-primary/12 ring-1 ring-primary/40"
                      : "border-border/65 bg-card/60 hover:border-border hover:bg-muted/40"
                  }`}
                >
                  <div className="flex items-center justify-between gap-1.5">
                    <span className="text-xs font-semibold truncate">{preset.label}</span>
                    <Badge variant={active ? "default" : "secondary"} className="text-[9px] px-1.5 py-0">
                      {preset.aspect}
                    </Badge>
                  </div>
                  <p className="text-[10px] text-muted-foreground mt-0.5 truncate">
                    {preset.subtitle}
                  </p>
                </button>
              );
            })}
          </div>

          {/* Render Action Row + Progress + Saved Path */}
          <div className="flex items-center justify-between gap-3 flex-wrap pt-2 border-t border-border/50">
            <div className="flex-1 min-w-[220px]">
              {rendering ? (
                <div className="space-y-1">
                  <div className="flex items-center justify-between text-xs">
                    <span className="text-muted-foreground">
                      Mixing procedural SFX, burning captions &amp; encoding H.264...
                    </span>
                    <span className="font-semibold tabular-nums">{renderProgress}%</span>
                  </div>
                  <div className="h-2 rounded-full bg-muted overflow-hidden">
                    <div
                      className="h-full bg-primary transition-all duration-300"
                      style={{ width: `${renderProgress}%` }}
                    />
                  </div>
                </div>
              ) : renderResult ? (
                <div
                  data-testid="render-auto-meme-result"
                  className="flex items-center gap-2 rounded-lg border border-emerald-500/40 bg-emerald-500/10 px-2.5 py-1.5 text-xs"
                >
                  <CheckCircle2 className="h-4 w-4 text-emerald-400 shrink-0" />
                  <span className="text-emerald-200 font-medium shrink-0">Saved:</span>
                  <code className="text-[11px] text-foreground truncate flex-1">
                    {renderResult.output_path}
                  </code>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="h-6 px-2 text-[11px] gap-1 shrink-0"
                    onClick={handleCopyOutputPath}
                  >
                    {copiedPath ? <Check className="h-3 w-3 text-emerald-400" /> : <Copy className="h-3 w-3" />}
                    {copiedPath ? "Copied" : "Copy"}
                  </Button>
                </div>
              ) : (
                <p className="text-xs text-muted-foreground">
                  Ready to render{" "}
                  <strong className="text-foreground">{activePresetConfig.label}</strong> with{" "}
                  <strong className="text-foreground">{plan.meme_overlays.length}</strong> meme
                  overlay{plan.meme_overlays.length === 1 ? "" : "s"} and{" "}
                  <strong className="text-foreground">{plan.sfx_cues.length}</strong> SFX cue
                  {plan.sfx_cues.length === 1 ? "" : "s"}.
                </p>
              )}
            </div>

            <Button
              type="button"
              data-testid="render-auto-meme-btn"
              disabled={rendering}
              onClick={handleRenderAndSave}
              className="gap-2 font-semibold shrink-0"
            >
              {rendering ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <Clapperboard className="h-4 w-4" />
              )}
              {rendering ? "Rendering..." : "Render & Save"}
            </Button>
          </div>
        </div>
      </CardContent>
    </Card>
  );
}
