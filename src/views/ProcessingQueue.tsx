import { useState, useEffect, useCallback, useMemo } from "react";
import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { open } from "@tauri-apps/plugin-dialog";
import { useNavigate } from "react-router-dom";
import { RotateCcw } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Progress } from "@/components/ui/progress";
import { clearProcessingQueue } from "@/lib/tauri";
import type { Clip } from "@/types";

interface Job {
  id: string;
  source_video: string;
  game_id: string | null;
  status: string;
  progress: number;
  clips_found: number;
  clips_approved: number;
  error: string | null;
  stage_detail: string | null;
  device: string | null;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
  elapsed_s?: number;
}

interface ProgressPayload {
  id: string;
  source_video?: string;
  game_id?: string | null;
  status?: string;
  stage?: string;
  progress?: number;
  clips_found?: number;
  stage_detail?: string | null;
  device?: string | null;
  elapsed_s?: number;
  error?: string | null;
}

interface GameSkillSummary {
  game_id: string;
  game_name: string;
  genre: string;
  version: number;
}

function isRawSignalStage(job: Job): boolean {
  if (["scoring", "processing", "done"].includes(job.status)) {
    return false;
  }
  if (job.status === "detecting") {
    return true;
  }
  const detail = (job.stage_detail ?? "").toLowerCase();
  return detail.includes("audio") || detail.includes("scene") || detail.includes("whisper");
}

function formatJobCountLabel(job: Job): string {
  if (isRawSignalStage(job)) {
    return `${job.clips_found} raw signal${job.clips_found !== 1 ? "s" : ""}`;
  }
  return `${job.clips_found} highlight clip${job.clips_found !== 1 ? "s" : ""}`;
}

function stageLabel(status: string, detail?: string | null): string {
  if (detail && detail.trim().length > 0) {
    return detail;
  }
  switch (status) {
    case "queued": return "Queued";
    case "detecting": return "Detecting highlights (audio + scene + speech)";
    case "scoring": return "Scoring candidates";
    case "processing": return "Extracting clips (FFmpeg)";
    case "done": return "Complete";
    case "failed": return "Failed";
    default: return status;
  }
}

function formatElapsed(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  const mins = Math.floor(s / 60);
  const rem = s % 60;
  const hrs = Math.floor(mins / 60);
  if (hrs > 0) {
    return `${hrs}:${String(mins % 60).padStart(2, "0")}:${String(rem).padStart(2, "0")}`;
  }
  return `${String(mins).padStart(2, "0")}:${String(rem).padStart(2, "0")}`;
}

function computeElapsedSeconds(job: Job, nowMs: number): number {
  if (typeof job.elapsed_s === "number" && job.elapsed_s >= 0) {
    return job.elapsed_s;
  }
  const ref = job.started_at || job.created_at;
  if (!ref) return 0;
  const normalized = ref.includes("T") ? ref : `${ref.replace(" ", "T")}Z`;
  const parsed = Date.parse(normalized);
  if (Number.isNaN(parsed)) return 0;
  return Math.max(0, (nowMs - parsed) / 1000);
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

function normalizeVideoKey(path: string): string {
  return path.replace(/\\/g, "/").trim().toLowerCase();
}

export function ProcessingQueue() {
  const navigate = useNavigate();
  const [jobs, setJobs] = useState<Job[]>([]);
  const [nowMs, setNowMs] = useState<number>(() => Date.now());
  const [pickingFile, setPickingFile] = useState(false);
  const [scanningWatch, setScanningWatch] = useState(false);
  const [discovered, setDiscovered] = useState<Array<{ path: string; filename: string; game_id: string | null; size_bytes: number; already_processed: boolean }>>([]);
  const [selectedSkill, setSelectedSkill] = useState<string>("default-gaming");
  const [skills, setSkills] = useState<Array<{ id: string; name: string }>>([]);
  const [gameSkillsById, setGameSkillsById] = useState<Record<string, GameSkillSummary>>({});
  const [parallelWorkers, setParallelWorkers] = useState<number>(2);
  const [queuePaused, setQueuePaused] = useState<boolean>(false);
  const [autoPausedByGame, setAutoPausedByGame] = useState<boolean>(false);
  const [recentClips, setRecentClips] = useState<Clip[]>([]);
  const [confirmClearScope, setConfirmClearScope] = useState<"queued" | "completed" | "failed" | null>(null);
  const [clearingScope, setClearingScope] = useState<boolean>(false);
  const [reprocessingJobId, setReprocessingJobId] = useState<string | null>(null);

  const loadRecentClips = useCallback(async () => {
    try {
      const list = await invoke<Clip[]>("list_clips", {
        gameId: null,
        status: null,
        limit: 200,
      });
      setRecentClips(Array.isArray(list) ? list : []);
    } catch {
      setRecentClips([]);
    }
  }, []);

  const loadGameSkills = useCallback(async () => {
    try {
      const list = await invoke<GameSkillSummary[]>("list_game_skills");
      const next: Record<string, GameSkillSummary> = {};
      for (const s of list) {
        if (s.game_id) {
          next[s.game_id.toLowerCase()] = s;
        }
      }
      setGameSkillsById(next);
    } catch { /* ignore */ }
  }, []);

  const loadQueueControl = useCallback(async () => {
    try {
      const st = await invoke<{ paused: boolean; auto_pause_while_gaming: boolean; game_running: boolean; effectively_paused: boolean }>("get_queue_control_status");
      if (st) {
        setQueuePaused(Boolean(st.paused));
        setAutoPausedByGame(Boolean(!st.paused && st.auto_pause_while_gaming && st.game_running));
      }
    } catch { /* ignore */ }
  }, []);

  const toggleQueuePause = async () => {
    try {
      const cmd = queuePaused ? "resume_processing_queue" : "pause_processing_queue";
      const st = await invoke<{ paused: boolean }>(cmd);
      setQueuePaused(Boolean(st?.paused));
      toast.info(st?.paused ? "Processing queue paused (new queued items will wait)" : "Processing queue resumed");
    } catch (e) {
      toast.error(`Queue control failed: ${e}`);
    }
  };

  const loadJobs = useCallback(async () => {
    try {
      const result = await invoke<Job[]>("get_processing_jobs");
      setJobs(result);
    } catch { setJobs([]); }
  }, []);

  useEffect(() => {
    invoke<Array<{ id: string; name: string }>>("list_processing_skills").then(setSkills).catch(() => {});
    loadGameSkills();
    loadRecentClips();
    invoke<Record<string, unknown>>("get_clipper_config").then(cfg => {
      if (typeof cfg?.active_skill === "string" && cfg.active_skill) setSelectedSkill(cfg.active_skill);
      if (typeof cfg?.parallel_workers === "number") setParallelWorkers(cfg.parallel_workers);
      if (typeof cfg?.queue_paused === "boolean") setQueuePaused(cfg.queue_paused);
    }).catch(() => {});
    loadQueueControl();
    let unlistenQueue: (() => void) | undefined;
    listen<{ paused?: boolean; auto_pause_while_gaming?: boolean; game_running?: boolean }>("queue-control-changed", (ev) => {
      if (typeof ev.payload?.paused === "boolean") setQueuePaused(ev.payload.paused);
      setAutoPausedByGame(Boolean(!ev.payload?.paused && ev.payload?.auto_pause_while_gaming && ev.payload?.game_running));
    }).then((fn) => { unlistenQueue = fn; });
    return () => { if (unlistenQueue) unlistenQueue(); };
  }, [loadQueueControl, loadGameSkills, loadRecentClips]);

  const scanWatchFolders = async () => {
    setScanningWatch(true);
    try {
      const found = await invoke<Array<{ path: string; filename: string; game_id: string | null; size_bytes: number; already_processed: boolean }>>("scan_watch_folders");
      setDiscovered(found);
      const pendingCount = found.filter(v => !v.already_processed).length;
      if (found.length === 0) {
        toast.info("No videos found in configured watch folders. Add a folder in Settings.");
      } else {
        toast.success(`Found ${found.length} video${found.length !== 1 ? "s" : ""} (${pendingCount} unprocessed)`);
      }
    } catch (e) {
      toast.error(`Scan failed: ${e}`);
    } finally {
      setScanningWatch(false);
    }
  };

  const processWatchBatch = async (paths: string[]) => {
    if (paths.length === 0) {
      toast.info("No unprocessed videos selected.");
      return;
    }
    try {
      const res = await invoke<{ queued: number; concurrency: number }>("process_batch_videos", {
        videoPaths: paths,
        maxConcurrency: parallelWorkers,
        skillId: selectedSkill,
      });
      toast.success(`Queued ${res.queued} video${res.queued !== 1 ? "s" : ""} (${res.concurrency} parallel workers)`);
      setTimeout(() => { loadJobs(); }, 400);
    } catch (e) {
      toast.error(`Batch start failed: ${e}`);
    }
  };

  useEffect(() => {
    loadJobs();
    const pollMs = jobs.some(j => !["done", "failed"].includes(j.status)) ? 2000 : 5000;
    const i = setInterval(loadJobs, pollMs);
    return () => clearInterval(i);
  }, [loadJobs, jobs.length]);

  useEffect(() => {
    let unlisten: (() => void) | undefined;
    listen<ProgressPayload>("processing-progress", (event) => {
      const payload = event.payload;
      if (!payload || !payload.id) return;
      setJobs((prev) => {
        const idx = prev.findIndex((j) => j.id === payload.id);
        if (idx === -1) {
          if (payload.source_video) {
            const created: Job = {
              id: payload.id,
              source_video: payload.source_video,
              game_id: payload.game_id ?? null,
              status: payload.status ?? "detecting",
              progress: payload.progress ?? 0,
              clips_found: payload.clips_found ?? 0,
              clips_approved: 0,
              error: payload.error ?? null,
              stage_detail: payload.stage_detail ?? null,
              device: payload.device ?? null,
              started_at: new Date().toISOString(),
              completed_at: null,
              created_at: new Date().toISOString(),
              elapsed_s: payload.elapsed_s,
            };
            return [created, ...prev];
          }
          loadJobs();
          return prev;
        }
        const next = [...prev];
        const cur = next[idx];
        next[idx] = {
          ...cur,
          status: payload.status ?? cur.status,
          progress: typeof payload.progress === "number" ? payload.progress : cur.progress,
          clips_found: typeof payload.clips_found === "number" ? payload.clips_found : cur.clips_found,
          stage_detail: payload.stage_detail !== undefined ? payload.stage_detail : cur.stage_detail,
          device: payload.device !== undefined ? payload.device : cur.device,
          elapsed_s: typeof payload.elapsed_s === "number" ? payload.elapsed_s : cur.elapsed_s,
          error: payload.error !== undefined ? payload.error : cur.error,
        };
        return next;
      });
      if (payload.status === "done" || payload.status === "failed") {
        loadJobs();
        loadGameSkills();
        loadRecentClips();
      }
    }).then((fn) => { unlisten = fn; });

    return () => {
      if (unlisten) unlisten();
    };
  }, [loadJobs, loadGameSkills, loadRecentClips]);

  const medalEventsByVideo = useMemo(() => {
    const map = new Map<string, number>();
    for (const c of recentClips) {
      if (!c.source_video) continue;
      const count = countMedalEventsFromRationale(c.rationale);
      if (count > 0) {
        const key = normalizeVideoKey(c.source_video);
        map.set(key, (map.get(key) ?? 0) + count);
      }
    }
    return map;
  }, [recentClips]);

  const runningJobs = jobs.filter(j => !["done", "failed", "queued"].includes(j.status));
  const queuedJobs = jobs.filter(j => j.status === "queued");
  const completedJobs = jobs.filter(j => j.status === "done");
  const failedJobs = jobs.filter(j => j.status === "failed");

  useEffect(() => {
    if (runningJobs.length === 0) return;
    const t = setInterval(() => setNowMs(Date.now()), 1000);
    return () => clearInterval(t);
  }, [runningJobs.length]);

  const processFile = async () => {
    if (pickingFile) return;
    setPickingFile(true);
    try {
      const file = await open({ multiple: false, filters: [{ name: "Video", extensions: ["mp4", "mkv", "mov", "avi", "webm"] }] });
      setPickingFile(false);
      if (!file) return;
      const name = typeof file === "string" ? file.split(/[/\\]/).pop() : String(file);
      toast.info(`Processing: ${name}`);
      const promise = invoke<Record<string, unknown>>("process_video_file", {
        videoPath: file,
        gameId: null,
        skillId: selectedSkill,
      });
      setTimeout(() => { loadJobs(); }, 250);
      const result = await promise;
      toast.success(`Done. Found ${result.candidates ?? 0} highlight clips.`);
      loadJobs();
    } catch (e) {
      setPickingFile(false);
      toast.error(`Failed: ${e}`);
      loadJobs();
    }
  };

  const cancelJob = async (jobId: string) => {
    try {
      await invoke("cancel_processing_job", { jobId });
      toast.info("Cancelling job...");
      await loadJobs();
    } catch (e) {
      toast.error(`Cancel failed: ${e}`);
    }
  };

  const deleteJob = async (jobId: string) => {
    try {
      await invoke("delete_processing_job", { jobId });
      toast.success("Job removed");
      loadJobs();
    } catch (e) { toast.error(`Delete failed: ${e}`); }
  };

  const handleClearQueueScope = async (scope: "queued" | "completed" | "failed") => {
    if (confirmClearScope !== scope) {
      setConfirmClearScope(scope);
      return;
    }
    setClearingScope(true);
    try {
      const count = await clearProcessingQueue(scope);
      setConfirmClearScope(null);
      toast.success(`Cleared ${count} ${scope} job${count !== 1 ? "s" : ""}`);
      await loadJobs();
    } catch (e) {
      toast.error(`Clear ${scope} failed: ${e}`);
    } finally {
      setClearingScope(false);
    }
  };

  const reprocessJob = async (job: Job) => {
    if (reprocessingJobId) return;
    setReprocessingJobId(job.id);
    try {
      const filename = job.source_video.split(/[/\\]/).pop() || job.source_video;
      toast.info(`Reprocessing: ${filename}`);
      const promise = invoke<Record<string, unknown>>("process_video_file", {
        videoPath: job.source_video,
        gameId: job.game_id,
        skillId: selectedSkill,
      });
      setTimeout(() => { loadJobs(); }, 250);
      const res = await promise;
      toast.success(`Reprocess complete. Found ${res?.candidates ?? 0} highlight clips.`);
      await loadJobs();
    } catch (e) {
      toast.error(`Reprocess failed: ${e}`);
      await loadJobs();
    } finally {
      setReprocessingJobId(null);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between flex-wrap gap-3">
        <div>
          <h2 className="text-2xl font-bold tracking-tight">Processing</h2>
          <p className="text-muted-foreground text-sm">
            Analyze single files or scan multi-game watch folders in parallel. Clips appear in Review once scored.
          </p>
        </div>
        <div className="flex items-center gap-2 flex-wrap">
          {skills.length > 0 && (
            <select
              aria-label="Processing Skill"
              className="text-xs bg-muted border border-border rounded px-2 py-1.5"
              value={selectedSkill}
              onChange={e => setSelectedSkill(e.target.value)}
            >
              {skills.map(s => (
                <option key={s.id} value={s.id}>{s.name}</option>
              ))}
            </select>
          )}
          <Button onClick={processFile}>Process Video File</Button>
          <Button variant="secondary" disabled={scanningWatch} onClick={scanWatchFolders}>
            {scanningWatch ? "Scanning..." : "Scan Watch Folders"}
          </Button>
          <Button variant={queuePaused ? "default" : "outline"} onClick={toggleQueuePause}>
            {queuePaused ? "Resume Queue" : "Pause Queue"}
          </Button>
          <Button variant="outline" onClick={() => navigate("/settings")}>Watch Folders</Button>
        </div>
      </div>

      {(queuePaused || autoPausedByGame) && (
        <Card className="border-amber-500/40 bg-amber-500/10">
          <CardContent className="py-3 flex items-center justify-between gap-2 text-xs">
            <span className="text-amber-300 font-medium">
              {queuePaused
                ? "Processing queue is paused. Queued recordings will start once resumed; completed stages remain checkpointed."
                : "Queue auto-paused while a game is running to keep GPU/CPU free for FPS."}
            </span>
            {queuePaused && (
              <Button size="sm" variant="outline" onClick={toggleQueuePause}>Resume</Button>
            )}
          </CardContent>
        </Card>
      )}

      {discovered.length > 0 && (
        <Card>
          <CardContent className="py-4 space-y-3">
            <div className="flex items-center justify-between gap-2 flex-wrap">
              <div>
                <h3 className="text-sm font-semibold">Watch Folder Recordings ({discovered.length} found)</h3>
                <p className="text-xs text-muted-foreground">
                  {discovered.filter(v => !v.already_processed).length} unprocessed · running up to {parallelWorkers} parallel workers
                </p>
              </div>
              <div className="flex gap-2">
                <Button
                  size="sm"
                  onClick={() => processWatchBatch(discovered.filter(v => !v.already_processed).map(v => v.path))}
                >
                  Process All New ({discovered.filter(v => !v.already_processed).length})
                </Button>
                <Button variant="ghost" size="sm" onClick={() => setDiscovered([])}>Hide</Button>
              </div>
            </div>
            <div className="space-y-1.5 max-h-52 overflow-y-auto">
              {discovered.slice(0, 40).map(v => (
                <div key={v.path} className="flex items-center justify-between gap-2 bg-muted/50 rounded px-2.5 py-1.5 text-xs">
                  <div className="flex items-center gap-2 min-w-0">
                    <Badge variant="outline" className="text-[10px] shrink-0">{v.game_id ?? "unknown"}</Badge>
                    <span className="truncate font-mono">{v.filename}</span>
                    <span className="text-muted-foreground shrink-0">{(v.size_bytes / (1024 * 1024)).toFixed(0)} MB</span>
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    {v.already_processed && <Badge variant="secondary" className="text-[10px]">Processed</Badge>}
                    <Button
                      variant="outline"
                      size="sm"
                      className="text-xs h-6 px-2"
                      onClick={() => processWatchBatch([v.path])}
                    >
                      {v.already_processed ? "Re-run" : "Queue"}
                    </Button>
                  </div>
                </div>
              ))}
            </div>
          </CardContent>
        </Card>
      )}

      {runningJobs.length > 0 && (
        <div className="space-y-3">
          <h3 className="text-sm font-semibold text-muted-foreground">Active</h3>
          {runningJobs.map(job => {
            const pct = Math.min(100, Math.max(0, Math.round(job.progress * 100)));
            const elapsed = formatElapsed(computeElapsedSeconds(job, nowMs));
            const isGpu = (job.device || "").toUpperCase().includes("GPU") || (job.device || "").toUpperCase().includes("CUDA");
            const gameSkill = job.game_id ? gameSkillsById[job.game_id.toLowerCase()] : undefined;
            return (
              <Card key={job.id}>
                <CardContent className="py-4 space-y-3">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2 min-w-0">
                      {job.game_id && <Badge variant="outline">{job.game_id}</Badge>}
                      {gameSkill && (
                        <Badge variant="secondary" className="text-[10px] shrink-0">
                          Game Skill v{gameSkill.version}
                        </Badge>
                      )}
                      <span className="font-medium text-sm truncate">{job.source_video.split(/[/\\]/).pop()}</span>
                      {job.device && (
                        <Badge variant={isGpu ? "default" : "secondary"} className="text-[11px] shrink-0">
                          {job.device}
                        </Badge>
                      )}
                    </div>
                    <div className="flex items-center gap-3 shrink-0">
                      <span className="text-xs text-muted-foreground tabular-nums">
                        {formatJobCountLabel(job)} · {elapsed}
                      </span>
                      <Button variant="ghost" size="sm" onClick={() => cancelJob(job.id)}>Cancel</Button>
                    </div>
                  </div>
                  <Progress value={pct} />
                  <div className="flex items-center justify-between text-xs gap-2">
                    <span className="text-blue-400 truncate">{stageLabel(job.status, job.stage_detail)}</span>
                    <span className="text-muted-foreground font-medium tabular-nums shrink-0">{pct}%</span>
                  </div>
                </CardContent>
              </Card>
            );
          })}
        </div>
      )}

      {queuedJobs.length > 0 && (
        <div className="space-y-3">
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-sm font-semibold text-muted-foreground">Queued ({queuedJobs.length})</h3>
            {confirmClearScope === "queued" ? (
              <div className="flex items-center gap-1">
                <Button
                  data-testid="clear-queued-confirm-btn"
                  variant="destructive"
                  size="sm"
                  className="h-7 px-2.5 text-xs"
                  disabled={clearingScope}
                  onClick={() => handleClearQueueScope("queued")}
                >
                  {clearingScope ? "Clearing..." : `Confirm Clear Queued (${queuedJobs.length})`}
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  className="h-7 px-2 text-xs"
                  disabled={clearingScope}
                  onClick={() => setConfirmClearScope(null)}
                >
                  Cancel
                </Button>
              </div>
            ) : (
              <Button
                data-testid="clear-queued-btn"
                variant="outline"
                size="sm"
                className="h-7 px-2.5 text-xs"
                disabled={clearingScope}
                onClick={() => handleClearQueueScope("queued")}
              >
                Clear Queued
              </Button>
            )}
          </div>
          {queuedJobs.map(job => {
            const gameSkill = job.game_id ? gameSkillsById[job.game_id.toLowerCase()] : undefined;
            return (
              <Card key={job.id} className="bg-muted/20 border-dashed">
                <CardContent className="py-3">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2 min-w-0">
                      {job.game_id && <Badge variant="outline">{job.game_id}</Badge>}
                      {gameSkill && (
                        <Badge variant="secondary" className="text-[10px] shrink-0">
                          Game Skill v{gameSkill.version}
                        </Badge>
                      )}
                      <span className="font-medium text-sm truncate">{job.source_video.split(/[/\\]/).pop()}</span>
                    </div>
                    <div className="flex items-center gap-3 shrink-0">
                      <span className="text-xs text-muted-foreground">
                        Queued · waiting for worker slot
                      </span>
                      <Button variant="ghost" size="sm" onClick={() => cancelJob(job.id)}>Cancel</Button>
                    </div>
                  </div>
                </CardContent>
              </Card>
            );
          })}
        </div>
      )}

      {runningJobs.length === 0 && queuedJobs.length === 0 && completedJobs.length === 0 && failedJobs.length === 0 && (
        <Card>
          <CardContent className="py-12 text-center text-muted-foreground">
            No processing jobs. Start a gaming session or drop a recording to process.
          </CardContent>
        </Card>
      )}

      {completedJobs.length > 0 && (
        <div className="space-y-3">
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-sm font-semibold text-muted-foreground">Completed ({completedJobs.length})</h3>
            {confirmClearScope === "completed" ? (
              <div className="flex items-center gap-1">
                <Button
                  data-testid="clear-completed-confirm-btn"
                  variant="destructive"
                  size="sm"
                  className="h-7 px-2.5 text-xs"
                  disabled={clearingScope}
                  onClick={() => handleClearQueueScope("completed")}
                >
                  {clearingScope ? "Clearing..." : `Confirm Clear Completed (${completedJobs.length})`}
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  className="h-7 px-2 text-xs"
                  disabled={clearingScope}
                  onClick={() => setConfirmClearScope(null)}
                >
                  Cancel
                </Button>
              </div>
            ) : (
              <Button
                data-testid="clear-completed-btn"
                variant="outline"
                size="sm"
                className="h-7 px-2.5 text-xs"
                disabled={clearingScope}
                onClick={() => handleClearQueueScope("completed")}
              >
                Clear Completed
              </Button>
            )}
          </div>
          {completedJobs.map(job => {
            const gameSkill = job.game_id ? gameSkillsById[job.game_id.toLowerCase()] : undefined;
            const medalCount = medalEventsByVideo.get(normalizeVideoKey(job.source_video)) ?? 0;
            return (
              <Card key={job.id} className="bg-muted/30">
                <CardContent className="py-3">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2 min-w-0">
                      {job.game_id && <Badge variant="outline">{job.game_id}</Badge>}
                      {gameSkill && (
                        <Badge variant="secondary" className="text-[10px] shrink-0">
                          Game Skill v{gameSkill.version}
                        </Badge>
                      )}
                      {medalCount > 0 && (
                        <Badge
                          data-testid="job-medal-badge"
                          variant="secondary"
                          className="text-[10px] shrink-0 border-amber-500/40 bg-amber-500/10 text-amber-300"
                        >
                          Medal: {medalCount} {medalCount === 1 ? "event" : "events"}
                        </Badge>
                      )}
                      <span className="text-sm truncate">{job.source_video.split(/[/\\]/).pop()}</span>
                      {job.device && <Badge variant="secondary" className="text-[11px] shrink-0">{job.device}</Badge>}
                    </div>
                    <div className="flex items-center gap-2 text-xs shrink-0">
                      <span className="text-green-400">{formatJobCountLabel(job)}</span>
                      <Button
                        variant="outline"
                        size="sm"
                        data-testid={`reprocess-job-btn-${job.id}`}
                        className="h-7 px-2 text-xs gap-1"
                        disabled={reprocessingJobId !== null}
                        onClick={() => reprocessJob(job)}
                      >
                        <RotateCcw className="h-3 w-3" />
                        {reprocessingJobId === job.id ? "Reprocessing..." : "Reprocess"}
                      </Button>
                      <Button variant="ghost" size="sm" onClick={() => navigate("/clips")}>View Clips</Button>
                      <Button variant="ghost" size="sm" onClick={() => deleteJob(job.id)}>Remove</Button>
                    </div>
                  </div>
                </CardContent>
              </Card>
            );
          })}
        </div>
      )}

      {failedJobs.length > 0 && (
        <div className="space-y-3">
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-sm font-semibold text-red-400">Failed ({failedJobs.length})</h3>
            {confirmClearScope === "failed" ? (
              <div className="flex items-center gap-1">
                <Button
                  data-testid="clear-failed-jobs-confirm-btn"
                  variant="destructive"
                  size="sm"
                  className="h-7 px-2.5 text-xs"
                  disabled={clearingScope}
                  onClick={() => handleClearQueueScope("failed")}
                >
                  {clearingScope ? "Clearing..." : `Confirm Clear Failed (${failedJobs.length})`}
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  className="h-7 px-2 text-xs"
                  disabled={clearingScope}
                  onClick={() => setConfirmClearScope(null)}
                >
                  Cancel
                </Button>
              </div>
            ) : (
              <Button
                data-testid="clear-failed-jobs-btn"
                variant="outline"
                size="sm"
                className="h-7 px-2.5 text-xs"
                disabled={clearingScope}
                onClick={() => handleClearQueueScope("failed")}
              >
                Clear Failed
              </Button>
            )}
          </div>
          {failedJobs.map(job => (
            <Card key={job.id} className="border-red-500/20">
              <CardContent className="py-3">
                <div className="flex items-center justify-between gap-2">
                  <div className="min-w-0">
                    <span className="text-sm truncate block">{job.source_video.split(/[/\\]/).pop()}</span>
                    <p className="text-xs text-red-400 mt-0.5">{job.error ?? "Unknown error"}</p>
                  </div>
                  <div className="flex gap-1 shrink-0">
                    <Button
                      variant="outline"
                      size="sm"
                      data-testid={`reprocess-job-btn-${job.id}`}
                      className="gap-1"
                      disabled={reprocessingJobId !== null}
                      onClick={() => reprocessJob(job)}
                    >
                      <RotateCcw className="h-3 w-3" />
                      {reprocessingJobId === job.id ? "Reprocessing..." : "Reprocess"}
                    </Button>
                    <Button variant="ghost" size="sm" onClick={() => deleteJob(job.id)}>Remove</Button>
                  </div>
                </div>
              </CardContent>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}
