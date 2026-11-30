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

const GAMES = ["All", "Valorant", "CS2", "Fortnite", "Apex", "League", "Overwatch", "Minecraft"];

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
  };
  return labels[gameId.toLowerCase()] ?? gameId;
}

export function ClipsDashboard() {
  const navigate = useNavigate();
  const [clips, setClips] = useState<Clip[]>([]);
  const [gameFilter, setGameFilter] = useState("All");
  const [statusFilter, setStatusFilter] = useState("all");
  const [moodSort, setMoodSort] = useState<MoodKey>("viral");
  const [submitting, setSubmitting] = useState(false);

  const loadClips = useCallback(async () => {
    try {
      const result = await invoke<Clip[]>("list_clips", {
        gameId: gameFilter === "All" ? null : gameFilter.toLowerCase(),
        status: statusFilter === "all" ? null : statusFilter,
        limit: 50,
      });
      setClips(result);
    } catch {
      setClips([]);
    }
  }, [gameFilter, statusFilter]);

  useEffect(() => { loadClips(); }, [loadClips]);

  const sortedClips = [...clips].sort((a, b) => {
    const aMoods = parseMoodScores(a.mood_scores as unknown as Record<string, number> | string | null);
    const bMoods = parseMoodScores(b.mood_scores as unknown as Record<string, number> | string | null);
    const aScore = aMoods?.[moodSort] ?? a.composite_score ?? 0;
    const bScore = bMoods?.[moodSort] ?? b.composite_score ?? 0;
    return bScore - aScore;
  });

  const approved = clips.filter(c => c.status === "approved").length;
  const pending = clips.filter(c => c.status === "detected" || c.status === "scored").length;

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
            <div className="text-2xl font-bold text-blue-400">0</div>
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
        <div className="ml-auto flex gap-2">
          {GAMES.map(g => (
            <Button
              key={g}
              variant={gameFilter === g ? "default" : "outline"}
              size="sm"
              onClick={() => setGameFilter(g)}
            >
              {g}
            </Button>
          ))}
        </div>
      </div>

      <div className="flex gap-2">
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

      <div className="space-y-3">
        {sortedClips.length === 0 && (
          <Card>
            <CardContent className="py-12 text-center text-muted-foreground">
              No clips yet. Process a recording or wait for your next session to end.
            </CardContent>
          </Card>
        )}
        {sortedClips.map(clip => {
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
                  <div className="mt-2 w-48">
                    <ConfidenceBar value={clip.decima_confidence ?? 0} />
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
    </div>
  );
}
