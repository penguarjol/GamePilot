import { useState, useEffect, useCallback, useMemo } from "react";
import { invoke } from "@tauri-apps/api/core";
import { open } from "@tauri-apps/plugin-dialog";
import { useNavigate, useSearchParams } from "react-router-dom";
import {
  Check,
  ChevronDown,
  ChevronRight,
  Layers,
  LayoutGrid,
  Loader2,
  Music,
  Pencil,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { toast } from "sonner";
import { TopDownClipStudio } from "@/components/TopDownClipStudio";
import {
  createCompilation,
  deleteClipsBulk,
  updateClipMetadata,
} from "@/lib/tauri";
import type { Clip, ClipStatusCounts, MontageIntroCard, MontageIntroStyle } from "@/types";

const MOOD_KEYS = ["skill", "funny", "montage", "viral"] as const;
type MoodKey = (typeof MOOD_KEYS)[number];

type GroupByMode = "status" | "game" | "video" | "theme";

const DEFAULT_GAMES = ["valorant", "cs2", "fortnite", "apex", "league", "overwatch", "minecraft"];

const INTRO_STYLES: ReadonlyArray<{ id: MontageIntroStyle; label: string }> = [
  { id: "minimal_dark", label: "Minimal Dark" },
  { id: "cinematic_glow", label: "Cinematic Glow" },
  { id: "kinetic_impact", label: "Kinetic Impact" },
];

const INTRO_DURATIONS = [1.5, 2.0, 2.5, 3.0, 3.5, 4.0] as const;

const BENTO_CARD = "bg-card/90 border-border/70 shadow-sm";

function isMontageIntroStyle(value: string): value is MontageIntroStyle {
  return value === "minimal_dark" || value === "cinematic_glow" || value === "kinetic_impact";
}

function isGroupByMode(value: string): value is GroupByMode {
  return value === "status" || value === "game" || value === "video" || value === "theme";
}

function scoreTone(score: number): string {
  if (score >= 90) return "text-green-400";
  if (score >= 75) return "text-blue-400";
  if (score >= 60) return "text-yellow-400";
  return "text-red-400";
}

function scoreLabel(score: number): string {
  if (score >= 90) return "Viral";
  if (score >= 75) return "Strong";
  if (score >= 60) return "Decent";
  return "Weak";
}

function statusBadge(status: string) {
  const variant =
    status === "approved" ? "default" :
    status === "rejected" ? "destructive" :
    status === "posted" ? "secondary" :
    "outline";
  return <Badge variant={variant}>{status}</Badge>;
}

function ConfidenceBar({ value, threshold = 0.8 }: { value: number; threshold?: number }) {
  const pct = value * 100;
  const threshPct = threshold * 100;
  return (
    <div className="relative h-1.5 rounded-full bg-muted overflow-hidden">
      <div
        className={`absolute left-0 top-0 h-full rounded-full ${pct >= threshPct ? "bg-green-500" : "bg-yellow-500"}`}
        style={{ width: `${pct}%` }}
      />
      <div
        className="absolute top-0 h-full w-0.5 bg-muted-foreground/50"
        style={{ left: `${threshPct}%` }}
      />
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

function countMedalEventsFromRationale(raw: string | null | undefined): number {
  if (!raw) return 0;
  try {
    const parsed = JSON.parse(raw) as { medal_events?: unknown };
    return Array.isArray(parsed?.medal_events) ? parsed.medal_events.length : 0;
  } catch {
    return 0;
  }
}

function formatGameLabel(gameId: string | null | undefined): string {
  if (!gameId) return "Unknown";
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
  return labels[gameId.toLowerCase()] ?? gameId
    .split(/[-_]+/)
    .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
    .join(" ");
}

function videoBasename(path: string): string {
  return path.split(/[/\\]/).pop() || path;
}

function slugKey(raw: string): string {
  return raw.toLowerCase().replace(/[^a-z0-9_-]+/g, "-").replace(/^-+|-+$/g, "") || "group";
}

interface ThemedMontageGroup {
  key: string;
  gameId: string;
  gameLabel: string;
  theme: string;
  clipIds: string[];
  count: number;
}

interface NativeMusicAsset {
  name: string;
  path: string;
}

interface MontageMusicAnalysisResponse {
  bpm?: number;
  duration_s?: number;
  duration_ms?: number;
  beat_drops?: number | number[];
  beat_drop_count?: number;
  drop_count?: number;
  beats_count?: number;
  fits_clips?: number;
  recommended_clip_count?: number;
  estimated_clips?: number;
}

interface NormalizedMusicAnalysis {
  bpm: number;
  durationS: number;
  beatDrops: number;
  fitsClips: number;
  isFallback: boolean;
}

function normalizeMusicAnalysis(
  raw: MontageMusicAnalysisResponse | null | undefined,
  isFallback: boolean
): NormalizedMusicAnalysis {
  const bpm =
    typeof raw?.bpm === "number" && Number.isFinite(raw.bpm) && raw.bpm > 0
      ? Math.round(raw.bpm)
      : 128;
  const durationS =
    typeof raw?.duration_s === "number" && Number.isFinite(raw.duration_s) && raw.duration_s > 0
      ? raw.duration_s
      : typeof raw?.duration_ms === "number" && Number.isFinite(raw.duration_ms) && raw.duration_ms > 0
        ? raw.duration_ms / 1000
        : 0;
  const beatDrops =
    typeof raw?.beat_drop_count === "number" && Number.isFinite(raw.beat_drop_count)
      ? Math.max(0, Math.round(raw.beat_drop_count))
      : typeof raw?.drop_count === "number" && Number.isFinite(raw.drop_count)
        ? Math.max(0, Math.round(raw.drop_count))
        : typeof raw?.beat_drops === "number" && Number.isFinite(raw.beat_drops)
          ? Math.max(0, Math.round(raw.beat_drops))
          : Array.isArray(raw?.beat_drops)
            ? raw.beat_drops.length
            : durationS > 0
              ? Math.max(2, Math.round(durationS / 16))
              : 4;
  const fitsClips =
    typeof raw?.fits_clips === "number" && Number.isFinite(raw.fits_clips) && raw.fits_clips > 0
      ? Math.round(raw.fits_clips)
      : typeof raw?.recommended_clip_count === "number" &&
          Number.isFinite(raw.recommended_clip_count) &&
          raw.recommended_clip_count > 0
        ? Math.round(raw.recommended_clip_count)
        : typeof raw?.estimated_clips === "number" &&
            Number.isFinite(raw.estimated_clips) &&
            raw.estimated_clips > 0
          ? Math.round(raw.estimated_clips)
          : durationS > 0
            ? Math.max(3, Math.round(durationS / 6))
            : 6;

  return { bpm, durationS, beatDrops, fitsClips, isFallback };
}

function formatMusicDuration(durationS: number): string {
  if (!Number.isFinite(durationS) || durationS <= 0) return "Auto";
  const total = Math.round(durationS);
  const mins = Math.floor(total / 60);
  const secs = total % 60;
  return mins > 0 ? `${mins}:${secs.toString().padStart(2, "0")}` : `${secs}s`;
}

interface AccordionGroup {
  key: string;
  testIdKey: string;
  label: string;
  dotClass: string;
  clips: Clip[];
  isPendingReview?: boolean;
  defaultCollapsed?: boolean;
}

function buildThemedGroups(clips: Clip[], activeGameFilter: string = "All"): ThemedMontageGroup[] {
  const buckets = new Map<string, { gameId: string; theme: string; clips: Clip[] }>();
  for (const clip of clips) {
    if (clip.status === "rejected") continue;
    const rawTheme = (clip.collection_theme ?? "").trim();
    if (!rawTheme) continue;
    const gameId = (clip.game_id ?? "").trim().toLowerCase();
    if (!gameId) continue;
    if (activeGameFilter !== "All" && gameId !== activeGameFilter.toLowerCase()) continue;
    const key = `${gameId}::${rawTheme.toLowerCase()}`;
    const existing = buckets.get(key);
    if (existing) {
      existing.clips.push(clip);
    } else {
      buckets.set(key, { gameId, theme: rawTheme, clips: [clip] });
    }
  }
  const groups: ThemedMontageGroup[] = [];
  for (const [key, bucket] of buckets.entries()) {
    if (bucket.clips.length < 2) continue;
    const ordered = [...bucket.clips].sort(
      (a, b) => (b.composite_score ?? 0) - (a.composite_score ?? 0)
    );
    groups.push({
      key,
      gameId: bucket.gameId,
      gameLabel: formatGameLabel(bucket.gameId),
      theme: bucket.theme,
      clipIds: ordered.map((c) => c.id),
      count: ordered.length,
    });
  }
  return groups.sort(
    (a, b) => b.count - a.count || a.gameLabel.localeCompare(b.gameLabel) || a.theme.localeCompare(b.theme)
  );
}

export function ClipsDashboard() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const initialStudioMode =
    searchParams.get("mode") === "studio" || searchParams.get("studio") === "1";
  const [clips, setClips] = useState<Clip[]>([]);
  const [statusCounts, setStatusCounts] = useState<ClipStatusCounts | null>(null);
  const [scheduledCount, setScheduledCount] = useState<number>(0);
  const [gameFilter, setGameFilter] = useState("All");
  const [videoFilter, setVideoFilter] = useState("All");
  const [formatFilter, setFormatFilter] = useState("all");
  const [statusFilter, setStatusFilter] = useState("all");
  const [moodSort, setMoodSort] = useState<MoodKey>("viral");
  const [groupBy, setGroupBy] = useState<GroupByMode>("status");
  const [collapsedAccordions, setCollapsedAccordions] = useState<Record<string, boolean>>({});
  const [montageAccordionOpen, setMontageAccordionOpen] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [buildingThemeKey, setBuildingThemeKey] = useState<string | null>(null);
  const [localMusic, setLocalMusic] = useState<NativeMusicAsset[]>([]);
  const [montageMusicPath, setMontageMusicPath] = useState("");
  const [montageBeatSync, setMontageBeatSync] = useState(false);
  const [montageSpeedRamp, setMontageSpeedRamp] = useState(false);
  const [montageSpringFx, setMontageSpringFx] = useState(true);
  const [montageSynthAudioFx, setMontageSynthAudioFx] = useState(true);
  const [musicAnalysis, setMusicAnalysis] = useState<NormalizedMusicAnalysis | null>(null);
  const [analyzingMusic, setAnalyzingMusic] = useState(false);
  const [montageIntro, setMontageIntro] = useState<MontageIntroCard>({ enabled: false });
  const [selectedIds, setSelectedIds] = useState<Set<string>>(() => new Set());
  const [bulkBusy, setBulkBusy] = useState(false);
  const [confirmBulkDelete, setConfirmBulkDelete] = useState(false);
  const [editingClipId, setEditingClipId] = useState<string | null>(null);
  const [editTitleDraft, setEditTitleDraft] = useState("");
  const [editThemeDraft, setEditThemeDraft] = useState("");
  const [savingEdit, setSavingEdit] = useState(false);
  const [viewMode, setViewMode] = useState<"library" | "studio">(
    initialStudioMode ? "studio" : "library"
  );
  const [studioClipId, setStudioClipId] = useState<string | null>(
    () => searchParams.get("clipId")
  );
  const [savedIntroDraft, setSavedIntroDraft] = useState<{
    title: string;
    duration_s: number;
    style: MontageIntroStyle;
  }>({
    title: "",
    duration_s: 2.5,
    style: "minimal_dark",
  });

  const loadClips = useCallback(async () => {
    const [clipsRes, countsRes, distRes] = await Promise.allSettled([
      invoke<Clip[]>("list_clips", {
        gameId: null,
        status: null,
        limit: 200,
      }),
      invoke<ClipStatusCounts>("get_clip_status_counts"),
      invoke<Array<{ status: string }>>("get_distribution_history"),
    ]);

    if (clipsRes.status === "fulfilled") {
      setClips(clipsRes.value);
    } else {
      setClips([]);
    }

    if (countsRes.status === "fulfilled" && countsRes.value) {
      setStatusCounts(countsRes.value);
    } else {
      setStatusCounts(null);
    }

    if (distRes.status === "fulfilled") {
      setScheduledCount(distRes.value.filter((d) => d.status === "scheduled").length);
    } else {
      setScheduledCount(0);
    }
  }, []);

  useEffect(() => {
    loadClips();
  }, [loadClips]);

  useEffect(() => {
    invoke<{ local_music?: NativeMusicAsset[] }>("list_native_assets")
      .then((res) => setLocalMusic(Array.isArray(res?.local_music) ? res.local_music : []))
      .catch(() => setLocalMusic([]));
  }, []);

  useEffect(() => {
    const trimmed = montageMusicPath.trim();
    if (!trimmed) {
      setMusicAnalysis(null);
      setAnalyzingMusic(false);
      setMontageBeatSync(false);
      return;
    }

    let active = true;
    setMontageBeatSync(true);
    setMontageSpringFx(true);
    setMontageSynthAudioFx(true);
    setAnalyzingMusic(true);

    invoke<MontageMusicAnalysisResponse>("analyze_montage_music", { musicPath: trimmed })
      .then((res) => {
        if (!active) return;
        setMusicAnalysis(normalizeMusicAnalysis(res, false));
      })
      .catch(() => {
        if (!active) return;
        setMusicAnalysis(normalizeMusicAnalysis(null, true));
      })
      .finally(() => {
        if (active) setAnalyzingMusic(false);
      });

    return () => {
      active = false;
    };
  }, [montageMusicPath]);

  const availableGames = Array.from(
    new Set(clips.map((c) => c.game_id).filter((g): g is string => Boolean(g)))
  ).sort();
  const availableVideos = Array.from(
    new Set(clips.map((c) => c.source_video).filter(Boolean))
  );

  const filteredClips = clips.filter((c) => {
    if (gameFilter !== "All" && (c.game_id ?? "").toLowerCase() !== gameFilter.toLowerCase()) return false;
    if (videoFilter !== "All" && c.source_video !== videoFilter) return false;
    if (statusFilter !== "all" && c.status !== statusFilter) return false;
    if (formatFilter !== "all" && (c.format_recommendation ?? "").toLowerCase() !== formatFilter) return false;
    return true;
  });

  const sortedClips = [...filteredClips].sort((a, b) => {
    const aMoods = parseMoodScores(a.mood_scores as unknown as Record<string, number> | string | null);
    const bMoods = parseMoodScores(b.mood_scores as unknown as Record<string, number> | string | null);
    const aScore = aMoods?.[moodSort] ?? a.composite_score ?? 0;
    const bScore = bMoods?.[moodSort] ?? b.composite_score ?? 0;
    return bScore - aScore;
  });

  const medalEventCountsByClipId = useMemo(() => {
    const map = new Map<string, number>();
    for (const c of clips) {
      const count = countMedalEventsFromRationale(c.rationale);
      if (count > 0) {
        map.set(c.id, count);
      }
    }
    return map;
  }, [clips]);

  const totalClipsCount = statusCounts?.total ?? clips.length;
  const approved = statusCounts?.approved ?? clips.filter((c) => c.status === "approved").length;
  const pending =
    statusCounts?.pending_review ??
    clips.filter((c) => c.status === "detected" || c.status === "scored").length;
  const themedGroups = buildThemedGroups(clips, gameFilter);

  const activeStudioClip = useMemo(() => {
    if (studioClipId) {
      const match = clips.find((c) => c.id === studioClipId);
      if (match) return match;
    }
    return sortedClips[0] ?? clips[0] ?? null;
  }, [studioClipId, clips, sortedClips]);

  const handleOpenQuickMemeStudio = (clip: Clip) => {
    setStudioClipId(clip.id);
    window.scrollTo({ top: 0, behavior: "smooth" });
  };

  const accordionGroups = useMemo<AccordionGroup[]>(() => {
    if (groupBy === "status") {
      const pendingClips = sortedClips.filter((c) => c.status === "detected" || c.status === "scored");
      const approvedClips = sortedClips.filter((c) => c.status === "approved");
      const processedClips = sortedClips.filter((c) => c.status === "processed");
      const postedClips = sortedClips.filter((c) => c.status === "posted");
      const rejectedClips = sortedClips.filter((c) => c.status === "rejected");
      const nonRejectedTotal = pendingClips.length + approvedClips.length + processedClips.length + postedClips.length;

      const buckets: AccordionGroup[] = [
        {
          key: "status:pending_review",
          testIdKey: "pending_review",
          label: "Pending Review",
          dotClass: "bg-amber-400",
          clips: pendingClips,
          isPendingReview: true,
        },
        {
          key: "status:approved",
          testIdKey: "approved",
          label: "Approved",
          dotClass: "bg-emerald-400",
          clips: approvedClips,
        },
        {
          key: "status:processed",
          testIdKey: "processed",
          label: "Processed",
          dotClass: "bg-violet-400",
          clips: processedClips,
        },
        {
          key: "status:posted",
          testIdKey: "posted",
          label: "Posted",
          dotClass: "bg-sky-400",
          clips: postedClips,
        },
        {
          key: "status:rejected",
          testIdKey: "rejected",
          label: "Rejected",
          dotClass: "bg-rose-400",
          clips: rejectedClips,
          defaultCollapsed: statusFilter === "all" && nonRejectedTotal > 0,
        },
      ];
      return buckets.filter((g) => g.clips.length > 0);
    }

    if (groupBy === "game") {
      const map = new Map<string, Clip[]>();
      for (const clip of sortedClips) {
        const g = (clip.game_id ?? "unknown").trim().toLowerCase() || "unknown";
        const arr = map.get(g);
        if (arr) arr.push(clip);
        else map.set(g, [clip]);
      }
      return Array.from(map.entries()).map(([gameId, items]) => ({
        key: `game:${gameId}`,
        testIdKey: `game-${slugKey(gameId)}`,
        label: formatGameLabel(gameId),
        dotClass: "bg-primary",
        clips: items,
      }));
    }

    if (groupBy === "video") {
      const map = new Map<string, Clip[]>();
      for (const clip of sortedClips) {
        const src = clip.source_video || "Unknown Source";
        const arr = map.get(src);
        if (arr) arr.push(clip);
        else map.set(src, [clip]);
      }
      return Array.from(map.entries()).map(([src, items]) => ({
        key: `video:${src}`,
        testIdKey: `video-${slugKey(videoBasename(src))}`,
        label: videoBasename(src),
        dotClass: "bg-sky-400",
        clips: items,
      }));
    }

    // groupBy === "theme"
    const map = new Map<string, Clip[]>();
    for (const clip of sortedClips) {
      const theme = (clip.collection_theme ?? "").trim() || "Uncategorized";
      const arr = map.get(theme);
      if (arr) arr.push(clip);
      else map.set(theme, [clip]);
    }
    return Array.from(map.entries()).map(([theme, items]) => ({
      key: `theme:${theme}`,
      testIdKey: `theme-${slugKey(theme)}`,
      label: theme,
      dotClass: "bg-violet-400",
      clips: items,
    }));
  }, [groupBy, sortedClips, statusFilter]);

  const isAccordionExpanded = (group: AccordionGroup): boolean => {
    if (group.key in collapsedAccordions) {
      return !collapsedAccordions[group.key];
    }
    return !group.defaultCollapsed;
  };

  const toggleAccordion = (group: AccordionGroup) => {
    const currentlyExpanded = isAccordionExpanded(group);
    setCollapsedAccordions((prev) => ({
      ...prev,
      [group.key]: currentlyExpanded,
    }));
  };

  const handleToggleMontageIntro = (checked: boolean) => {
    if (checked) {
      setMontageIntro({
        enabled: true,
        title: savedIntroDraft.title,
        duration_s: savedIntroDraft.duration_s,
        style: savedIntroDraft.style,
      });
    } else {
      if (montageIntro.enabled) {
        setSavedIntroDraft({
          title: montageIntro.title,
          duration_s: montageIntro.duration_s,
          style: montageIntro.style,
        });
      }
      setMontageIntro({ enabled: false });
    }
  };

  const handleBrowseMontageMusic = async () => {
    try {
      const picked = await open({
        multiple: false,
        filters: [{ name: "Audio", extensions: ["mp3", "wav", "m4a", "ogg", "flac"] }],
      });
      if (typeof picked === "string" && picked) {
        setMontageMusicPath(picked);
        toast.success(`Selected montage music "${videoBasename(picked)}"`);
      }
    } catch (e) {
      toast.error(`Music selection failed: ${e}`);
    }
  };

  const toggleSelectClip = (clipId: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(clipId)) next.delete(clipId);
      else next.add(clipId);
      return next;
    });
    setConfirmBulkDelete(false);
  };

  const clearSelection = () => {
    setSelectedIds(new Set());
    setConfirmBulkDelete(false);
  };

  const handleBulkStatusUpdate = async (status: "scored" | "approved", label: string) => {
    const ids = Array.from(selectedIds);
    if (ids.length === 0 || bulkBusy) return;
    setBulkBusy(true);
    try {
      await Promise.all(ids.map((id) => updateClipMetadata(id, { status })));
      toast.success(`${label} ${ids.length} clip${ids.length !== 1 ? "s" : ""}`);
      clearSelection();
      await loadClips();
    } catch (e) {
      toast.error(`Bulk update failed: ${e}`);
    } finally {
      setBulkBusy(false);
    }
  };

  const handleBulkDelete = async () => {
    const ids = Array.from(selectedIds);
    if (ids.length === 0 || bulkBusy) return;
    if (!confirmBulkDelete) {
      setConfirmBulkDelete(true);
      return;
    }
    setBulkBusy(true);
    try {
      const removed = await deleteClipsBulk(ids, true);
      toast.success(`Deleted ${removed} clip${removed !== 1 ? "s" : ""}`);
      clearSelection();
      await loadClips();
    } catch (e) {
      toast.error(`Bulk delete failed: ${e}`);
    } finally {
      setBulkBusy(false);
    }
  };

  const handleStartRename = (clip: Clip) => {
    setEditingClipId(clip.id);
    setEditTitleDraft(clip.title ?? "");
    setEditThemeDraft(clip.collection_theme ?? "");
  };

  const handleSaveRename = async (clipId: string) => {
    if (savingEdit) return;
    setSavingEdit(true);
    try {
      await updateClipMetadata(clipId, {
        title: editTitleDraft.trim() || undefined,
        collectionTheme: editThemeDraft.trim(),
      });
      setClips((prev) =>
        prev.map((c) =>
          c.id === clipId
            ? {
                ...c,
                title: editTitleDraft.trim() || c.title,
                collection_theme: editThemeDraft.trim() || null,
              }
            : c
        )
      );
      setEditingClipId(null);
      toast.success("Clip metadata updated");
    } catch (e) {
      toast.error(`Update failed: ${e}`);
    } finally {
      setSavingEdit(false);
    }
  };

  const handleBuildMontage = async (group: ThemedMontageGroup) => {
    if (buildingThemeKey) return;
    setBuildingThemeKey(group.key);
    const montageLabel = `${group.gameLabel} · ${group.theme}`;
    toast.info(`Building "${montageLabel}" montage from ${group.count} clips...`);
    try {
      const trimmedMusic = montageMusicPath.trim();
      const res = await createCompilation({
        theme: group.theme,
        gameId: group.gameId,
        clipIds: group.clipIds,
        transition: "fade",
        includeTitleCard: montageIntro.enabled,
        titleCard: montageIntro.enabled ? (montageIntro.title.trim() || montageLabel) : null,
        titleCardDurationS: montageIntro.enabled ? montageIntro.duration_s : null,
        titleCardStyle: montageIntro.enabled ? montageIntro.style : null,
        musicPath: trimmedMusic || null,
        beatSync: trimmedMusic ? true : montageBeatSync,
        speedRamp: montageSpeedRamp,
        springFx: trimmedMusic ? montageSpringFx : false,
        synthAudioFx: trimmedMusic ? montageSynthAudioFx : false,
      });
      const secs = Math.round((res?.duration_ms ?? 0) / 1000);
      const extras = [
        res?.beat_synced ? (res.bpm ? `beat-synced ${Math.round(res.bpm)} BPM` : "beat-synced") : "",
        res?.speed_ramped ? "speed-ramped" : "",
        res?.spring_fx ? "spring FX" : "",
        res?.synth_audio_fx ? "synth beat FX" : "",
      ].filter(Boolean).join(", ");
      toast.success(
        `Montage ready: "${montageLabel}" (${res?.clips_used ?? group.count} clips${secs > 0 ? `, ${secs}s` : ""}${extras ? ` · ${extras}` : ""})`
      );
      await loadClips();
    } catch (e) {
      toast.error(`Montage build failed: ${e}`);
    } finally {
      setBuildingThemeKey(null);
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <div>
          <h2 className="text-2xl font-bold tracking-tight">Your Clips</h2>
          <p className="text-muted-foreground text-sm">
            {totalClipsCount} clips found. {pending} waiting for review.
          </p>
        </div>
        <div className="flex items-center gap-2.5 flex-wrap">
          {/* View Mode Toggle: Top-Down Studio vs Library Grid */}
          <div
            role="group"
            aria-label="Clips View Mode"
            className="inline-flex items-center rounded-lg border border-border/75 bg-card/90 p-0.5 shadow-sm"
          >
            <Button
              type="button"
              size="sm"
              variant={viewMode === "studio" ? "default" : "ghost"}
              data-testid="clips-view-mode-studio"
              className="h-7 px-2.5 text-xs gap-1.5"
              onClick={() => {
                setViewMode("studio");
                if (!studioClipId && (sortedClips[0] ?? clips[0])) {
                  setStudioClipId((sortedClips[0] ?? clips[0]).id);
                }
              }}
            >
              <Layers className="h-3.5 w-3.5" />
              Top-Down Studio
            </Button>
            <Button
              type="button"
              size="sm"
              variant={viewMode === "library" ? "default" : "ghost"}
              data-testid="clips-view-mode-library"
              className="h-7 px-2.5 text-xs gap-1.5"
              onClick={() => setViewMode("library")}
            >
              <LayoutGrid className="h-3.5 w-3.5" />
              Library Grid
            </Button>
          </div>

          <Button disabled={submitting} onClick={async () => {
            if (submitting) return;
            setSubmitting(true);
            try {
              const file = await open({
                multiple: false,
                filters: [{ name: "Video", extensions: ["mp4", "mkv", "mov", "avi", "webm"] }],
              });
              if (!file) return;
              toast.info(`Processing: ${typeof file === "string" ? file.split(/[/\\]/).pop() : file}`);
              const result = await invoke("process_video_file", { videoPath: file, gameId: null });
              toast.success(`Done! Found ${(result as Record<string, unknown>).candidates ?? 0} highlight clips.`);
              loadClips();
            } catch (e) {
              toast.error(`Processing failed: ${e}`);
            } finally {
              setSubmitting(false);
            }
          }}>{submitting ? "Processing..." : "Process New Video"}</Button>
        </div>
      </div>

      {/* Noir Bento KPI Strip */}
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-3.5">
        <Card className={`${BENTO_CARD} hover:border-border transition-colors`}>
          <CardContent className="pt-4">
            <div className="text-2xl font-bold tabular-nums">{totalClipsCount}</div>
            <div className="text-xs text-muted-foreground">Total Clips</div>
          </CardContent>
        </Card>
        <Card className={`${BENTO_CARD} hover:border-emerald-500/35 transition-colors`}>
          <CardContent className="pt-4">
            <div className="text-2xl font-bold text-emerald-400 tabular-nums">{approved}</div>
            <div className="text-xs text-muted-foreground">Approved</div>
          </CardContent>
        </Card>
        <Card className={`${BENTO_CARD} hover:border-amber-500/35 transition-colors`}>
          <CardContent className="pt-4">
            <div data-testid="clips-pending-count" className="text-2xl font-bold text-amber-400 tabular-nums">
              {pending}
            </div>
            <div className="text-xs text-muted-foreground">Pending Review</div>
          </CardContent>
        </Card>
        <Card className={`${BENTO_CARD} hover:border-sky-500/35 transition-colors`}>
          <CardContent className="pt-4">
            <div className="text-2xl font-bold text-sky-400 tabular-nums">{scheduledCount}</div>
            <div className="text-xs text-muted-foreground">Scheduled Posts</div>
          </CardContent>
        </Card>
      </div>

      {/* Top-Down Clip & Auto-Meme Studio Panel */}
      {(viewMode === "studio" || studioClipId !== null) && (
        activeStudioClip ? (
          <TopDownClipStudio
            clip={activeStudioClip}
            allClips={sortedClips.length > 0 ? sortedClips : clips}
            onSelectClip={(selected) => setStudioClipId(selected.id)}
            onClose={
              viewMode === "library"
                ? () => setStudioClipId(null)
                : () => {
                    setViewMode("library");
                    setStudioClipId(null);
                  }
            }
            onRenderComplete={() => {
              loadClips();
            }}
          />
        ) : (
          <Card className={BENTO_CARD}>
            <CardContent className="py-10 text-center space-y-2">
              <Sparkles className="h-6 w-6 text-primary mx-auto" />
              <p className="text-sm font-semibold">Top-Down Auto-Meme Studio</p>
              <p className="text-xs text-muted-foreground">
                Process a recording first to unlock peak-synced meme overlays, SFX soundboard cues, and 9:16 Whop exports.
              </p>
            </CardContent>
          </Card>
        )
      )}

      {/* Filter & Grouping Toolbar */}
      <div className="rounded-xl border border-border/70 bg-card/80 p-3 space-y-2.5 shadow-sm">
        <div className="flex items-center gap-2.5 flex-wrap">
          <span className="text-xs font-medium text-muted-foreground">Sort by:</span>
          <Tabs value={moodSort} onValueChange={(v) => setMoodSort(v as MoodKey)}>
            <TabsList>
              {MOOD_KEYS.map((m) => (
                <TabsTrigger key={m} value={m} className="capitalize">{m}</TabsTrigger>
              ))}
            </TabsList>
          </Tabs>

          <select
            aria-label="Group Clips By"
            data-testid="clips-group-by-select"
            className="text-xs bg-muted border border-border rounded px-2 py-1.5"
            value={groupBy}
            onChange={(e) => {
              if (isGroupByMode(e.target.value)) setGroupBy(e.target.value);
            }}
          >
            <option value="status">Group: Status</option>
            <option value="game">Group: Game</option>
            <option value="video">Group: Source Video</option>
            <option value="theme">Group: Theme</option>
          </select>

          <select
            aria-label="Filter by Source Video"
            className="text-xs bg-muted border border-border rounded px-2 py-1.5 max-w-[220px]"
            value={videoFilter}
            onChange={(e) => setVideoFilter(e.target.value)}
          >
            <option value="All">All Videos ({availableVideos.length})</option>
            {availableVideos.map((v) => (
              <option key={v} value={v}>{videoBasename(v)}</option>
            ))}
          </select>

          <select
            aria-label="Filter by Format"
            className="text-xs bg-muted border border-border rounded px-2 py-1.5"
            value={formatFilter}
            onChange={(e) => setFormatFilter(e.target.value)}
          >
            <option value="all">All Formats</option>
            <option value="standalone">Standalone</option>
            <option value="montage">Montage</option>
            <option value="compilation">Compilation</option>
            <option value="skip">Weak / Skip</option>
          </select>

          <Button
            variant={groupBy === "video" ? "default" : "outline"}
            size="sm"
            className="text-xs"
            onClick={() => setGroupBy((g) => (g === "video" ? "status" : "video"))}
          >
            {groupBy === "video" ? "Grouped by Video" : "Group by Video"}
          </Button>
        </div>

        <div className="flex items-center justify-between gap-2 flex-wrap pt-1 border-t border-border/50">
          <div className="flex gap-1.5 flex-wrap">
            {["all", "detected", "scored", "approved", "rejected", "posted"].map((s) => (
              <Button
                key={s}
                variant={statusFilter === s ? "default" : "ghost"}
                size="sm"
                onClick={() => setStatusFilter(s)}
                className="capitalize h-7 px-2.5 text-xs"
              >
                {s}
              </Button>
            ))}
          </div>

          <div className="flex gap-1.5 flex-wrap">
            <Button
              variant={gameFilter === "All" ? "default" : "outline"}
              size="sm"
              className="h-7 px-2.5 text-xs"
              onClick={() => setGameFilter("All")}
            >
              All
            </Button>
            {(availableGames.length > 0 ? availableGames : DEFAULT_GAMES).map((g) => (
              <Button
                key={g}
                variant={gameFilter.toLowerCase() === g.toLowerCase() ? "default" : "outline"}
                size="sm"
                className="h-7 px-2.5 text-xs"
                onClick={() => setGameFilter(g)}
              >
                {formatGameLabel(g)}
              </Button>
            ))}
          </div>
        </div>
      </div>

      {/* Collapsible Themed Montages Ready Accordion */}
      <Card data-testid="montage-accordion" className="border-primary/30 bg-card/90 shadow-sm overflow-hidden">
        <button
          type="button"
          data-testid="montage-accordion-toggle"
          aria-expanded={montageAccordionOpen}
          onClick={() => setMontageAccordionOpen((open) => !open)}
          className="w-full flex items-center justify-between gap-2 px-4 py-3 text-left hover:bg-muted/30 transition-colors cursor-pointer"
        >
          <div className="flex items-center gap-2 min-w-0">
            <span className="h-2 w-2 rounded-full bg-primary shrink-0" />
            <span className="text-xs font-semibold">Themed Montages Ready</span>
            <Badge variant="secondary" className="text-[10px] tabular-nums">
              {themedGroups.length}
            </Badge>
            <span className="text-[11px] text-muted-foreground hidden sm:inline truncate">
              1-click crossfade compilation with loudness normalization
            </span>
          </div>
          {montageAccordionOpen ? (
            <ChevronDown className="h-4 w-4 text-muted-foreground shrink-0" />
          ) : (
            <ChevronRight className="h-4 w-4 text-muted-foreground shrink-0" />
          )}
        </button>

        {montageAccordionOpen && (
          <CardContent className="pt-3 pb-3.5 px-4 space-y-3 border-t border-border/50">
            {/* Step 1: Music-First Track Selection & Beat Analysis */}
            <div className="rounded-lg border border-primary/25 bg-background/70 p-3 space-y-2.5">
              <div className="flex items-center justify-between gap-2 flex-wrap">
                <div className="flex items-center gap-2">
                  <Badge variant="default" className="text-[10px] px-1.5 py-0">
                    Step 1
                  </Badge>
                  <Music className="h-3.5 w-3.5 text-primary shrink-0" />
                  <span className="text-xs font-semibold">Select Music Track</span>
                  <span className="text-[11px] text-muted-foreground hidden sm:inline">
                    Pick a song first to detect BPM &amp; sync highlight cuts to the beat
                  </span>
                </div>
                {montageMusicPath && (
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="h-6 px-2 text-[11px] text-muted-foreground"
                    onClick={() => setMontageMusicPath("")}
                  >
                    Clear Track
                  </Button>
                )}
              </div>

              <div className="flex items-center gap-2 flex-wrap">
                <select
                  aria-label="Montage Music Track"
                  className="text-xs bg-muted border border-border rounded px-2.5 py-1.5 min-w-[210px] max-w-[300px] flex-1"
                  value={montageMusicPath}
                  onChange={(e) => setMontageMusicPath(e.target.value)}
                >
                  <option value="">Choose from music library...</option>
                  {localMusic.map((m) => (
                    <option key={m.path} value={m.path}>{m.name}</option>
                  ))}
                  {montageMusicPath && !localMusic.some((m) => m.path === montageMusicPath) && (
                    <option value={montageMusicPath}>{videoBasename(montageMusicPath)}</option>
                  )}
                </select>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="h-7 px-2.5 text-xs"
                  onClick={handleBrowseMontageMusic}
                >
                  Browse Audio File...
                </Button>
              </div>

              {montageMusicPath.trim() && (
                <div
                  data-testid="montage-music-analysis"
                  className="flex items-center gap-2 flex-wrap rounded-md border border-emerald-500/30 bg-emerald-500/5 px-2.5 py-1.5 text-[11px]"
                >
                  {analyzingMusic ? (
                    <span className="inline-flex items-center gap-1.5 text-muted-foreground">
                      <Loader2 className="h-3.5 w-3.5 animate-spin text-primary" />
                      Analyzing track BPM &amp; beat drops...
                    </span>
                  ) : musicAnalysis ? (
                    <>
                      <Badge variant="secondary" className="text-[11px] font-semibold tabular-nums border-emerald-500/40 bg-emerald-500/15 text-emerald-300">
                        {musicAnalysis.bpm} BPM
                      </Badge>
                      <span className="text-muted-foreground tabular-nums">
                        Duration: <strong className="text-foreground">{formatMusicDuration(musicAnalysis.durationS)}</strong>
                      </span>
                      <span className="text-muted-foreground">·</span>
                      <span className="text-muted-foreground tabular-nums">
                        <strong className="text-foreground">{musicAnalysis.beatDrops}</strong> Beat Drops detected
                      </span>
                      <span className="text-muted-foreground">·</span>
                      <span className="text-muted-foreground tabular-nums">
                        Fits <strong className="text-foreground">~{musicAnalysis.fitsClips} clips</strong>
                      </span>
                      {musicAnalysis.isFallback && (
                        <span className="text-[10px] text-muted-foreground ml-auto">(estimated)</span>
                      )}
                    </>
                  ) : null}
                </div>
              )}

              <div className="flex items-center gap-3 flex-wrap pt-1 border-t border-border/50 text-xs">
                <label className="flex items-center gap-1.5 cursor-pointer text-[11px]">
                  <input
                    type="checkbox"
                    aria-label="Beat-Sync Montage"
                    checked={montageBeatSync}
                    onChange={(e) => setMontageBeatSync(e.target.checked)}
                  />
                  <span>Beat-Sync to Song</span>
                </label>
                <label className="flex items-center gap-1.5 cursor-pointer text-[11px]">
                  <input
                    type="checkbox"
                    aria-label="Speed-Ramp Montage"
                    checked={montageSpeedRamp}
                    onChange={(e) => setMontageSpeedRamp(e.target.checked)}
                  />
                  <span>Speed-Ramp Impacts</span>
                </label>
                {montageMusicPath.trim() && (
                  <>
                    <label className="flex items-center gap-1.5 cursor-pointer text-[11px]">
                      <input
                        type="checkbox"
                        data-testid="montage-spring-fx-toggle"
                        aria-label="Spring Physics Beat FX"
                        checked={montageSpringFx}
                        onChange={(e) => setMontageSpringFx(e.target.checked)}
                      />
                      <span>Spring Physics Beat FX</span>
                    </label>
                    <label className="flex items-center gap-1.5 cursor-pointer text-[11px]">
                      <input
                        type="checkbox"
                        data-testid="montage-synth-audio-fx-toggle"
                        aria-label="Synth Beat Risers & Drops"
                        checked={montageSynthAudioFx}
                        onChange={(e) => setMontageSynthAudioFx(e.target.checked)}
                      />
                      <span>Synth Beat Risers &amp; Drops</span>
                    </label>
                  </>
                )}
                <label className="flex items-center gap-1.5 cursor-pointer text-[11px] ml-auto">
                  <input
                    type="checkbox"
                    data-testid="montage-intro-toggle"
                    aria-label="Include Intro Title Card"
                    checked={montageIntro.enabled}
                    onChange={(e) => handleToggleMontageIntro(e.target.checked)}
                  />
                  <span className="font-medium">Include Intro Title Card</span>
                </label>
              </div>
            </div>

            {montageIntro.enabled && (
              <div
                data-testid="montage-intro-options"
                className="grid grid-cols-1 sm:grid-cols-[1fr_130px_160px] gap-2 rounded-md border border-primary/25 bg-primary/5 px-3 py-2 text-xs"
              >
                <label className="space-y-1">
                  <span className="text-[10px] uppercase tracking-wider text-muted-foreground block">
                    Intro Title Text
                  </span>
                  <input
                    type="text"
                    data-testid="montage-intro-title"
                    aria-label="Intro Title Text"
                    className="w-full text-xs bg-background border border-border rounded px-2 py-1"
                    placeholder="Optional custom title (defaults to Game · Theme)"
                    value={montageIntro.title}
                    onChange={(e) =>
                      setMontageIntro({
                        ...montageIntro,
                        title: e.target.value,
                      })
                    }
                  />
                </label>
                <label className="space-y-1">
                  <span className="text-[10px] uppercase tracking-wider text-muted-foreground block">
                    Duration (1.5s–4s)
                  </span>
                  <select
                    data-testid="montage-intro-duration"
                    aria-label="Intro Title Duration"
                    className="w-full text-xs bg-background border border-border rounded px-2 py-1 tabular-nums"
                    value={montageIntro.duration_s}
                    onChange={(e) =>
                      setMontageIntro({
                        ...montageIntro,
                        duration_s: Number(e.target.value) || 2.5,
                      })
                    }
                  >
                    {INTRO_DURATIONS.map((sec) => (
                      <option key={sec} value={sec}>{sec.toFixed(1)}s</option>
                    ))}
                  </select>
                </label>
                <label className="space-y-1">
                  <span className="text-[10px] uppercase tracking-wider text-muted-foreground block">
                    Style
                  </span>
                  <select
                    data-testid="montage-intro-style"
                    aria-label="Intro Title Style"
                    className="w-full text-xs bg-background border border-border rounded px-2 py-1"
                    value={montageIntro.style}
                    onChange={(e) => {
                      if (isMontageIntroStyle(e.target.value)) {
                        setMontageIntro({
                          ...montageIntro,
                          style: e.target.value,
                        });
                      }
                    }}
                  >
                    {INTRO_STYLES.map((st) => (
                      <option key={st.id} value={st.id}>{st.label}</option>
                    ))}
                  </select>
                </label>
              </div>
            )}

            {/* Step 2: Themed Montage Group Cards */}
            {themedGroups.length > 0 ? (
              <div className="space-y-1.5">
                <div className="flex items-center gap-2">
                  <Badge variant="outline" className="text-[10px] px-1.5 py-0">
                    Step 2
                  </Badge>
                  <span className="text-xs font-medium text-muted-foreground">
                    Choose a Theme &amp; Build
                  </span>
                </div>
                <div className="flex flex-wrap gap-2">
                  {themedGroups.map((group) => {
                    const isBuilding = buildingThemeKey === group.key;
                    const hasMusic = Boolean(montageMusicPath.trim());
                    const buildBtnLabel = isBuilding
                      ? "Building..."
                      : hasMusic
                        ? musicAnalysis
                          ? `Build Beat-Synced Montage (${musicAnalysis.bpm} BPM)`
                          : "Build Beat-Synced Montage"
                        : "Build Montage";
                    return (
                      <div
                        key={group.key}
                        className="flex flex-col gap-1.5 rounded-md border border-border/70 bg-background/80 px-2.5 py-2 text-xs"
                      >
                        <div className="flex items-center gap-2 flex-wrap">
                          <Badge variant="outline" className="text-[10px] capitalize">
                            {group.gameLabel}
                          </Badge>
                          <Badge variant="secondary" className="text-[11px]">
                            {group.theme} ({group.count} clips)
                          </Badge>
                          <Button
                            size="sm"
                            variant="default"
                            className="text-xs h-6 px-2.5"
                            disabled={buildingThemeKey !== null}
                            onClick={() => handleBuildMontage(group)}
                          >
                            {buildBtnLabel}
                          </Button>
                        </div>
                        {!hasMusic && (
                          <span className="text-[10px] text-muted-foreground">
                            Pick a song above to beat-sync cuts
                          </span>
                        )}
                      </div>
                    );
                  })}
                </div>
              </div>
            ) : (
              <p className="text-[11px] text-muted-foreground">
                Process 2+ clips with a matching game and theme to unlock 1-click themed montages.
              </p>
            )}
          </CardContent>
        )}
      </Card>

      {/* Collapsible Noir Bento Clip Accordions */}
      <div className="space-y-3">
        {sortedClips.length === 0 && (
          <Card className={BENTO_CARD}>
            <CardContent className="py-12 text-center text-muted-foreground">
              No clips match the active filters. Process a recording or adjust your filters above.
            </CardContent>
          </Card>
        )}

        {accordionGroups.map((group) => {
          const expanded = isAccordionExpanded(group);
          return (
            <div
              key={group.key}
              data-testid={`clips-accordion-${group.testIdKey}`}
              className="rounded-xl border border-border/70 bg-card/85 shadow-sm overflow-hidden"
            >
              <div
                role="button"
                tabIndex={0}
                aria-expanded={expanded}
                onClick={() => toggleAccordion(group)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    toggleAccordion(group);
                  }
                }}
                className="flex items-center justify-between gap-2 px-4 py-2.5 bg-muted/25 hover:bg-muted/40 transition-colors cursor-pointer select-none"
              >
                <div className="flex items-center gap-2.5 min-w-0">
                  <span className={`h-2.5 w-2.5 rounded-full shrink-0 ${group.dotClass}`} />
                  <span className="text-sm font-semibold truncate">{group.label}</span>
                  <Badge variant="secondary" className="text-[11px] tabular-nums">
                    {group.clips.length}
                  </Badge>
                </div>
                <div className="flex items-center gap-2 shrink-0">
                  {group.isPendingReview && (
                    <Button
                      type="button"
                      size="sm"
                      variant="default"
                      className="h-7 px-2.5 text-xs"
                      onClick={(e) => {
                        e.stopPropagation();
                        navigate("/review");
                      }}
                    >
                      Review Pending →
                    </Button>
                  )}
                  {expanded ? (
                    <ChevronDown className="h-4 w-4 text-muted-foreground" />
                  ) : (
                    <ChevronRight className="h-4 w-4 text-muted-foreground" />
                  )}
                </div>
              </div>

              {expanded && (
                <div className="p-3 space-y-2.5 border-t border-border/50">
                  {group.clips.map((clip) => {
                    const parsedMoods = parseMoodScores(clip.mood_scores as unknown as Record<string, number> | string | null);
                    const medalCount = medalEventCountsByClipId.get(clip.id) ?? 0;
                    const fmt = clip.format_recommendation?.toLowerCase();
                    const fmtLabel =
                      fmt === "standalone" ? "Standalone" :
                      fmt === "montage" ? (clip.collection_theme ? `Montage · ${clip.collection_theme}` : "Montage") :
                      fmt === "compilation" ? (clip.collection_theme ? `Compilation · ${clip.collection_theme}` : "Compilation") :
                      fmt === "skip" ? "Skip" : null;
                    const isSelected = selectedIds.has(clip.id);
                    const isEditing = editingClipId === clip.id;
                    return (
                      <Card
                        key={clip.id}
                        data-testid={`clip-card-${clip.id}`}
                        className={`cursor-pointer bg-background/60 transition-all duration-150 ${
                          isSelected
                            ? "border-primary/70 ring-1 ring-primary/40 bg-primary/5 shadow-sm"
                            : studioClipId === clip.id
                              ? "border-violet-400/60 ring-1 ring-violet-400/35 bg-violet-500/5 shadow-sm"
                              : "border-border/60 hover:border-primary/40 hover:bg-muted/45 hover:shadow-md hover:-translate-y-[1px]"
                        }`}
                        onClick={() => {
                          if (!isEditing) navigate(`/editor?clipId=${clip.id}`);
                        }}
                      >
                        <CardContent className="py-3.5">
                          <div className="flex items-start gap-3">
                            <div
                              className="pt-1 shrink-0"
                              onClick={(e) => e.stopPropagation()}
                            >
                              <input
                                type="checkbox"
                                data-testid={`clip-select-${clip.id}`}
                                aria-label={`Select ${clip.title ?? "clip"}`}
                                checked={isSelected}
                                onChange={() => toggleSelectClip(clip.id)}
                                className="h-4 w-4 rounded border-border accent-primary cursor-pointer"
                              />
                            </div>
                            <div className="flex-1 min-w-0">
                              <div className="flex items-center gap-2 mb-1 flex-wrap">
                                <Badge variant="outline" className="text-xs">{formatGameLabel(clip.game_id)}</Badge>
                                {fmtLabel && (
                                  <Badge variant={fmt === "standalone" ? "default" : "secondary"} className="text-[11px]">
                                    {fmtLabel}
                                  </Badge>
                                )}
                                {clip.edited_clip_path && (
                                  <Badge variant="outline" className="text-[11px] text-green-400 border-green-500/40">
                                    AI Edit
                                  </Badge>
                                )}
                                {medalCount > 0 && (
                                  <Badge
                                    data-testid="clip-medal-badge"
                                    variant="secondary"
                                    className="text-[11px] border-amber-500/40 bg-amber-500/10 text-amber-300"
                                  >
                                    Medal: {medalCount} {medalCount === 1 ? "event" : "events"}
                                  </Badge>
                                )}
                                {!isEditing && (
                                  <>
                                    <span className="font-medium">{clip.title ?? "Untitled Clip"}</span>
                                    <button
                                      type="button"
                                      data-testid={`clip-rename-btn-${clip.id}`}
                                      aria-label={`Rename ${clip.title ?? "clip"}`}
                                      title="Edit title & theme"
                                      onClick={(e) => {
                                        e.stopPropagation();
                                        handleStartRename(clip);
                                      }}
                                      className="p-1 rounded text-muted-foreground hover:text-foreground hover:bg-muted/80 transition-colors cursor-pointer"
                                    >
                                      <Pencil className="h-3 w-3" />
                                    </button>
                                  </>
                                )}
                                <span className="text-xs text-muted-foreground ml-auto tabular-nums">
                                  {clip.duration_ms ? `${(clip.duration_ms / 1000).toFixed(0)}s` : ""}
                                </span>
                                <Button
                                  type="button"
                                  size="sm"
                                  variant={studioClipId === clip.id ? "default" : "outline"}
                                  data-testid={`clip-auto-meme-btn-${clip.id}`}
                                  title="Open Quick Meme Studio for this clip"
                                  className="h-6 px-2 text-[11px] gap-1 border-primary/45 text-primary hover:bg-primary/15 hover:text-primary"
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    handleOpenQuickMemeStudio(clip);
                                  }}
                                >
                                  <Sparkles className="h-3 w-3" />
                                  Auto-Meme
                                </Button>
                                {statusBadge(clip.status)}
                              </div>
                              {isEditing && (
                                <div
                                  className="my-2 flex items-center gap-2 flex-wrap rounded-md border border-primary/40 bg-muted/40 p-2"
                                  onClick={(e) => e.stopPropagation()}
                                >
                                  <input
                                    type="text"
                                    data-testid="clip-rename-title-input"
                                    aria-label="Clip Title"
                                    placeholder="Clip title"
                                    value={editTitleDraft}
                                    onChange={(e) => setEditTitleDraft(e.target.value)}
                                    onKeyDown={(e) => {
                                      if (e.key === "Enter") handleSaveRename(clip.id);
                                      if (e.key === "Escape") setEditingClipId(null);
                                    }}
                                    className="text-xs bg-background border border-border rounded px-2 py-1 min-w-[180px] flex-1"
                                  />
                                  <input
                                    type="text"
                                    data-testid="clip-rename-theme-input"
                                    aria-label="Collection Theme"
                                    placeholder="Collection theme (optional)"
                                    value={editThemeDraft}
                                    onChange={(e) => setEditThemeDraft(e.target.value)}
                                    onKeyDown={(e) => {
                                      if (e.key === "Enter") handleSaveRename(clip.id);
                                      if (e.key === "Escape") setEditingClipId(null);
                                    }}
                                    className="text-xs bg-background border border-border rounded px-2 py-1 min-w-[140px]"
                                  />
                                  <Button
                                    type="button"
                                    size="sm"
                                    data-testid="clip-rename-save-btn"
                                    className="h-7 px-2.5 text-xs gap-1"
                                    disabled={savingEdit}
                                    onClick={() => handleSaveRename(clip.id)}
                                  >
                                    <Check className="h-3 w-3" />
                                    {savingEdit ? "Saving..." : "Save"}
                                  </Button>
                                  <Button
                                    type="button"
                                    variant="ghost"
                                    size="sm"
                                    className="h-7 px-2 text-xs gap-1"
                                    disabled={savingEdit}
                                    onClick={() => setEditingClipId(null)}
                                  >
                                    <X className="h-3 w-3" />
                                    Cancel
                                  </Button>
                                </div>
                              )}
                              {clip.transcript && (
                                <p className="text-sm text-muted-foreground truncate">{clip.transcript}</p>
                              )}
                              <div className="mt-2 flex items-center gap-2">
                                <div className="w-40">
                                  <ConfidenceBar value={clip.decima_confidence ?? 0.5} />
                                </div>
                                <span className="text-[11px] text-muted-foreground truncate">{videoBasename(clip.source_video)}</span>
                              </div>
                            </div>
                            <div className="grid grid-cols-2 gap-x-4 gap-y-1 text-right shrink-0">
                              {parsedMoods && MOOD_KEYS.map((m) => (
                                <div key={m} className="text-xs">
                                  <span className="text-muted-foreground capitalize">{m}</span>{" "}
                                  <span className={`font-semibold tabular-nums ${scoreTone(parsedMoods[m] ?? 0)}`}>
                                    {Math.round(parsedMoods[m] ?? 0)}
                                  </span>
                                </div>
                              ))}
                              {!parsedMoods && clip.composite_score != null && (
                                <div>
                                  <span className={`text-lg font-bold tabular-nums ${scoreTone(clip.composite_score)}`}>
                                    {Math.round(clip.composite_score)}
                                  </span>
                                  <div className="text-xs text-muted-foreground">
                                    {scoreLabel(clip.composite_score)}
                                  </div>
                                </div>
                              )}
                            </div>
                          </div>
                        </CardContent>
                      </Card>
                    );
                  })}
                </div>
              )}
            </div>
          );
        })}
      </div>

      {/* Floating Bulk Action Bar */}
      {selectedIds.size > 0 && (
        <div
          data-testid="clips-bulk-action-bar"
          className="fixed bottom-5 left-1/2 -translate-x-1/2 z-40 flex items-center gap-2 flex-wrap rounded-xl border border-primary/40 bg-card/95 backdrop-blur-md px-4 py-2.5 shadow-xl"
        >
          <Badge variant="secondary" className="text-xs tabular-nums mr-1">
            {selectedIds.size} selected
          </Badge>
          <Button
            type="button"
            size="sm"
            variant="default"
            data-testid="bulk-approve-btn"
            className="h-7 px-2.5 text-xs"
            disabled={bulkBusy}
            onClick={() => handleBulkStatusUpdate("approved", "Approved")}
          >
            Approve Selected
          </Button>
          <Button
            type="button"
            size="sm"
            variant="outline"
            data-testid="bulk-move-review-btn"
            className="h-7 px-2.5 text-xs"
            disabled={bulkBusy}
            onClick={() => handleBulkStatusUpdate("scored", "Moved to Review")}
          >
            Move to Review
          </Button>
          {confirmBulkDelete ? (
            <div className="flex items-center gap-1">
              <Button
                type="button"
                size="sm"
                variant="destructive"
                data-testid="bulk-delete-confirm-btn"
                className="h-7 px-2.5 text-xs gap-1"
                disabled={bulkBusy}
                onClick={handleBulkDelete}
              >
                <Trash2 className="h-3 w-3" />
                {bulkBusy ? "Deleting..." : `Confirm Delete (${selectedIds.size})`}
              </Button>
              <Button
                type="button"
                size="sm"
                variant="ghost"
                className="h-7 px-2 text-xs"
                disabled={bulkBusy}
                onClick={() => setConfirmBulkDelete(false)}
              >
                Cancel
              </Button>
            </div>
          ) : (
            <Button
              type="button"
              size="sm"
              variant="destructive"
              data-testid="bulk-delete-btn"
              className="h-7 px-2.5 text-xs gap-1"
              disabled={bulkBusy}
              onClick={handleBulkDelete}
            >
              <Trash2 className="h-3 w-3" />
              Delete Selected
            </Button>
          )}
          <Button
            type="button"
            size="sm"
            variant="ghost"
            data-testid="bulk-clear-selection-btn"
            className="h-7 px-2 text-xs"
            disabled={bulkBusy}
            onClick={clearSelection}
          >
            Clear Selection
          </Button>
        </div>
      )}
    </div>
  );
}
