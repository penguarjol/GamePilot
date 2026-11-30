import { useState, useEffect, useCallback } from "react";
import { invoke } from "@tauri-apps/api/core";
import { open } from "@tauri-apps/plugin-dialog";
import { useNavigate } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { toast } from "sonner";
import type { Clip } from "@/types";

const MOOD_KEYS = ["skill", "funny", "montage", "viral"] as const;
type MoodKey = (typeof MOOD_KEYS)[number];

const DEFAULT_GAMES = ["valorant", "cs2", "fortnite", "apex", "league", "overwatch", "minecraft"];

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
    .map(w => w.charAt(0).toUpperCase() + w.slice(1))
    .join(" ");
}

function videoBasename(path: string): string {
  return path.split(/[/\\]/).pop() || path;
}

interface ThemedMontageGroup {
  key: string;
  gameId: string;
  gameLabel: string;
  theme: string;
  clipIds: string[];
  count: number;
}

interface CompilationResult {
  clip_id: string;
  output_path: string;
  clips_used: number;
  duration_ms: number;
  beat_synced?: boolean;
  bpm?: number;
  speed_ramped?: boolean;
}

interface NativeMusicAsset {
  name: string;
  path: string;
}

function buildThemedGroups(clips: Clip[], activeGameFilter: string = "All"): ThemedMontageGroup[] {
  const buckets = new Map<string, { gameId: string; theme: string; clips: Clip[] }>();
  for (const clip of clips) {
    if (clip.status === "rejected") continue;
    const rawTheme = (clip.collection_theme ?? "").trim();
    if (!rawTheme) continue;
    const gameId = (clip.game_id ?? "").trim().toLowerCase();
    // Never mix different games (or unknown game with a known game) in one montage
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
      clipIds: ordered.map(c => c.id),
      count: ordered.length,
    });
  }
  return groups.sort(
    (a, b) => b.count - a.count || a.gameLabel.localeCompare(b.gameLabel) || a.theme.localeCompare(b.theme)
  );
}

export function ClipsDashboard() {
  const navigate = useNavigate();
  const [clips, setClips] = useState<Clip[]>([]);
  const [scheduledCount, setScheduledCount] = useState<number>(0);
  const [gameFilter, setGameFilter] = useState("All");
  const [videoFilter, setVideoFilter] = useState("All");
  const [formatFilter, setFormatFilter] = useState("all");
  const [statusFilter, setStatusFilter] = useState("all");
  const [moodSort, setMoodSort] = useState<MoodKey>("viral");
  const [groupByVideo, setGroupByVideo] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [buildingThemeKey, setBuildingThemeKey] = useState<string | null>(null);
  const [localMusic, setLocalMusic] = useState<NativeMusicAsset[]>([]);
  const [montageMusicPath, setMontageMusicPath] = useState("");
  const [montageBeatSync, setMontageBeatSync] = useState(false);
  const [montageSpeedRamp, setMontageSpeedRamp] = useState(false);

  const loadClips = useCallback(async () => {
    try {
      const result = await invoke<Clip[]>("list_clips", {
        gameId: null,
        status: null,
        limit: 200,
      });
      setClips(result);
    } catch {
      setClips([]);
    }
    try {
      const dist = await invoke<Array<{ status: string }>>("get_distribution_history");
      setScheduledCount(dist.filter(d => d.status === "scheduled").length);
    } catch {
      setScheduledCount(0);
    }
  }, []);

  useEffect(() => { loadClips(); }, [loadClips]);

  useEffect(() => {
    invoke<{ local_music?: NativeMusicAsset[] }>("list_native_assets")
      .then(res => setLocalMusic(Array.isArray(res?.local_music) ? res.local_music : []))
      .catch(() => setLocalMusic([]));
  }, []);

  const availableGames = Array.from(
    new Set(clips.map(c => c.game_id).filter((g): g is string => Boolean(g)))
  ).sort();
  const availableVideos = Array.from(
    new Set(clips.map(c => c.source_video).filter(Boolean))
  );

  const filteredClips = clips.filter(c => {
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

  const approved = clips.filter(c => c.status === "approved").length;
  const pending = clips.filter(c => c.status === "detected" || c.status === "scored").length;
  const themedGroups = buildThemedGroups(clips, gameFilter);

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

  const handleBuildMontage = async (group: ThemedMontageGroup) => {
    if (buildingThemeKey) return;
    setBuildingThemeKey(group.key);
    const montageLabel = `${group.gameLabel} · ${group.theme}`;
    toast.info(`Building "${montageLabel}" montage from ${group.count} clips...`);
    try {
      const res = await invoke<CompilationResult>("build_themed_compilation", {
        theme: group.theme,
        gameId: group.gameId,
        clipIds: group.clipIds,
        transition: "fade",
        titleCard: montageLabel,
        musicPath: montageMusicPath.trim() || null,
        beatSync: montageBeatSync,
        speedRamp: montageSpeedRamp,
      });
      const secs = Math.round((res?.duration_ms ?? 0) / 1000);
      const extras = [
        res?.beat_synced ? (res.bpm ? `beat-synced ${Math.round(res.bpm)} BPM` : "beat-synced") : "",
        res?.speed_ramped ? "speed-ramped" : "",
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

  const groupedEntries: Array<[string, Clip[]]> = groupByVideo
    ? Object.entries(
        sortedClips.reduce<Record<string, Clip[]>>((acc, c) => {
          const key = c.source_video || "Unknown Source";
          (acc[key] ??= []).push(c);
          return acc;
        }, {})
      )
    : [["", sortedClips]];

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-2xl font-bold tracking-tight">Your Clips</h2>
          <p className="text-muted-foreground text-sm">
            {clips.length} clips found. {pending} waiting for review.
          </p>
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

      <div className="grid grid-cols-4 gap-4">
        <Card>
          <CardContent className="pt-4">
            <div className="text-2xl font-bold">{clips.length}</div>
            <div className="text-xs text-muted-foreground">Total Clips</div>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="pt-4">
            <div className="text-2xl font-bold text-green-400">{approved}</div>
            <div className="text-xs text-muted-foreground">Approved</div>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="pt-4">
            <div className="text-2xl font-bold text-yellow-400">{pending}</div>
            <div className="text-xs text-muted-foreground">Pending Review</div>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="pt-4">
            <div className="text-2xl font-bold text-blue-400">{scheduledCount}</div>
            <div className="text-xs text-muted-foreground">Scheduled Posts</div>
          </CardContent>
        </Card>
      </div>

      <div className="flex items-center gap-3 flex-wrap">
        <span className="text-xs font-medium text-muted-foreground">Sort by:</span>
        <Tabs value={moodSort} onValueChange={(v) => setMoodSort(v as MoodKey)}>
          <TabsList>
            {MOOD_KEYS.map(m => (
              <TabsTrigger key={m} value={m} className="capitalize">{m}</TabsTrigger>
            ))}
          </TabsList>
        </Tabs>

        <select
          aria-label="Filter by Source Video"
          className="text-xs bg-muted border border-border rounded px-2 py-1.5 max-w-[240px]"
          value={videoFilter}
          onChange={e => setVideoFilter(e.target.value)}
        >
          <option value="All">All Videos ({availableVideos.length})</option>
          {availableVideos.map(v => (
            <option key={v} value={v}>{videoBasename(v)}</option>
          ))}
        </select>

        <select
          aria-label="Filter by Format"
          className="text-xs bg-muted border border-border rounded px-2 py-1.5"
          value={formatFilter}
          onChange={e => setFormatFilter(e.target.value)}
        >
          <option value="all">All Formats</option>
          <option value="standalone">Standalone</option>
          <option value="montage">Montage</option>
          <option value="compilation">Compilation</option>
          <option value="skip">Weak / Skip</option>
        </select>

        <Button
          variant={groupByVideo ? "default" : "outline"}
          size="sm"
          className="text-xs"
          onClick={() => setGroupByVideo(g => !g)}
        >
          {groupByVideo ? "Grouped by Video" : "Group by Video"}
        </Button>

        <div className="ml-auto flex gap-1.5 flex-wrap">
          <Button
            variant={gameFilter === "All" ? "default" : "outline"}
            size="sm"
            onClick={() => setGameFilter("All")}
          >
            All
          </Button>
          {(availableGames.length > 0 ? availableGames : DEFAULT_GAMES).map(g => (
            <Button
              key={g}
              variant={gameFilter.toLowerCase() === g.toLowerCase() ? "default" : "outline"}
              size="sm"
              onClick={() => setGameFilter(g)}
            >
              {formatGameLabel(g)}
            </Button>
          ))}
        </div>
      </div>

      <div className="flex gap-2 flex-wrap">
        {["all", "detected", "scored", "approved", "rejected", "posted"].map(s => (
          <Button
            key={s}
            variant={statusFilter === s ? "default" : "ghost"}
            size="sm"
            onClick={() => setStatusFilter(s)}
            className="capitalize"
          >
            {s}
          </Button>
        ))}
      </div>

      {themedGroups.length > 0 && (
        <Card className="border-primary/30 bg-primary/5">
          <CardContent className="py-3 space-y-2">
            <div className="flex items-center justify-between gap-2 flex-wrap">
              <span className="text-xs font-semibold">Themed Montages Ready</span>
              <span className="text-[11px] text-muted-foreground">
                1-click crossfade compilation with loudness normalization
              </span>
            </div>
            <div className="flex items-center gap-2.5 flex-wrap rounded-md border border-border/60 bg-background/60 px-2.5 py-1.5 text-xs">
              <span className="text-[11px] font-medium text-muted-foreground shrink-0">Beat-Synced Montage:</span>
              <select
                aria-label="Montage Music Track"
                className="text-xs bg-muted border border-border rounded px-2 py-1 max-w-[200px]"
                value={montageMusicPath}
                onChange={e => setMontageMusicPath(e.target.value)}
              >
                <option value="">No music track</option>
                {localMusic.map(m => (
                  <option key={m.path} value={m.path}>{m.name}</option>
                ))}
                {montageMusicPath && !localMusic.some(m => m.path === montageMusicPath) && (
                  <option value={montageMusicPath}>{videoBasename(montageMusicPath)}</option>
                )}
              </select>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-6 px-2 text-[11px]"
                onClick={handleBrowseMontageMusic}
              >
                Browse Music...
              </Button>
              <label className="flex items-center gap-1.5 cursor-pointer text-[11px]">
                <input
                  type="checkbox"
                  aria-label="Beat-Sync Montage"
                  checked={montageBeatSync}
                  onChange={e => setMontageBeatSync(e.target.checked)}
                />
                <span>Beat-Sync to Song</span>
              </label>
              <label className="flex items-center gap-1.5 cursor-pointer text-[11px]">
                <input
                  type="checkbox"
                  aria-label="Speed-Ramp Montage"
                  checked={montageSpeedRamp}
                  onChange={e => setMontageSpeedRamp(e.target.checked)}
                />
                <span>Speed-Ramp Impacts</span>
              </label>
            </div>
            <div className="flex flex-wrap gap-2">
              {themedGroups.map(group => {
                const isBuilding = buildingThemeKey === group.key;
                return (
                  <div
                    key={group.key}
                    className="flex items-center gap-2 rounded-md border border-border bg-background/80 px-2.5 py-1.5 text-xs"
                  >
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
                      {isBuilding ? "Building..." : "Build Montage"}
                    </Button>
                  </div>
                );
              })}
            </div>
          </CardContent>
        </Card>
      )}

      <div className="space-y-3">
        {sortedClips.length === 0 && (
          <Card>
            <CardContent className="py-12 text-center text-muted-foreground">
              No clips match the active filters. Process a recording or adjust your filters above.
            </CardContent>
          </Card>
        )}
        {groupedEntries.map(([groupSource, groupClips]) => (
          <div key={groupSource || "flat"} className="space-y-3">
            {groupByVideo && groupSource && (
              <div className="flex items-center justify-between pt-2 border-b border-border pb-1">
                <span className="text-xs font-semibold font-mono truncate">{videoBasename(groupSource)}</span>
                <span className="text-xs text-muted-foreground">{groupClips.length} clip{groupClips.length !== 1 ? "s" : ""}</span>
              </div>
            )}
            {groupClips.map(clip => {
              const parsedMoods = parseMoodScores(clip.mood_scores as unknown as Record<string, number> | string | null);
              const fmt = clip.format_recommendation?.toLowerCase();
              const fmtLabel =
                fmt === "standalone" ? "Standalone" :
                fmt === "montage" ? (clip.collection_theme ? `Montage · ${clip.collection_theme}` : "Montage") :
                fmt === "compilation" ? (clip.collection_theme ? `Compilation · ${clip.collection_theme}` : "Compilation") :
                fmt === "skip" ? "Skip" : null;
              return (
                <Card key={clip.id} className="cursor-pointer hover:bg-muted/50 transition-colors" onClick={() => navigate(`/editor?clipId=${clip.id}`)}>
                  <CardContent className="py-4">
                    <div className="flex items-start gap-4">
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
                          <span className="font-medium">{clip.title ?? "Untitled Clip"}</span>
                          <span className="text-xs text-muted-foreground ml-auto">
                            {clip.duration_ms ? `${(clip.duration_ms / 1000).toFixed(0)}s` : ""}
                          </span>
                          {statusBadge(clip.status)}
                        </div>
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
                        {parsedMoods && MOOD_KEYS.map(m => (
                          <div key={m} className="text-xs">
                            <span className="text-muted-foreground capitalize">{m}</span>{" "}
                            <span className={`font-semibold ${scoreTone(parsedMoods[m] ?? 0)}`}>
                              {Math.round(parsedMoods[m] ?? 0)}
                            </span>
                          </div>
                        ))}
                        {!parsedMoods && clip.composite_score != null && (
                          <div>
                            <span className={`text-lg font-bold ${scoreTone(clip.composite_score)}`}>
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
        ))}
      </div>
    </div>
  );
}
