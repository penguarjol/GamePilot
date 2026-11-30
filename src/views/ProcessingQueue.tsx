import { useState, useEffect, useCallback } from "react";
import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { open } from "@tauri-apps/plugin-dialog";
import { useNavigate } from "react-router-dom";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Progress } from "@/components/ui/progress";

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

export function ProcessingQueue() {
  const navigate = useNavigate();
  const [jobs, setJobs] = useState<Job[]>([]);
  const [nowMs, setNowMs] = useState<number>(() => Date.now());
  const [pickingFile, setPickingFile] = useState(false);

  const loadJobs = useCallback(async () => {
    try {
      const result = await invoke<Job[]>("get_processing_jobs");
      setJobs(result);
    } catch { setJobs([]); }
  }, []);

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
      }
    }).then((fn) => { unlisten = fn; });

    return () => {
      if (unlisten) unlisten();
    };
  }, [loadJobs]);

  const activeJobs = jobs.filter(j => !["done", "failed"].includes(j.status));
  const completedJobs = jobs.filter(j => j.status === "done");
  const failedJobs = jobs.filter(j => j.status === "failed");

  useEffect(() => {
    if (activeJobs.length === 0) return;
    const t = setInterval(() => setNowMs(Date.now()), 1000);
    return () => clearInterval(t);
  }, [activeJobs.length]);

  const processFile = async () => {
    if (pickingFile) return;
    setPickingFile(true);
    try {
      const file = await open({ multiple: false, filters: [{ name: "Video", extensions: ["mp4", "mkv", "mov", "avi", "webm"] }] });
      setPickingFile(false);
      if (!file) return;
      const name = typeof file === "string" ? file.split(/[/\\]/).pop() : String(file);
      toast.info(`Processing: ${name}`);
      const promise = invoke<Record<string, unknown>>("process_video_file", { videoPath: file, gameId: null });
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

  const clearCompleted = async () => {
    try {
      const count = await invoke<number>("clear_completed_jobs");
      toast.success(`Cleared ${count} job${count !== 1 ? "s" : ""}`);
      loadJobs();
    } catch (e) { toast.error(`Clear failed: ${e}`); }
  };

  const retryJob = async (job: Job) => {
    try {
      toast.info("Retrying...");
      const promise = invoke("process_video_file", { videoPath: job.source_video, gameId: job.game_id });
      setTimeout(() => { loadJobs(); }, 250);
      await promise;
      toast.success("Retry complete");
      loadJobs();
    } catch (e) {
      toast.error(`Retry failed: ${e}`);
      loadJobs();
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-2xl font-bold tracking-tight">Processing</h2>
          <p className="text-muted-foreground text-sm">
            Recordings are analyzed after each session. Clips appear in Review once scored.
          </p>
        </div>
        <div className="flex gap-2">
          <Button onClick={processFile}>Process Video File</Button>
          <Button variant="outline" onClick={() => navigate("/settings")}>Watch Folders</Button>
        </div>
      </div>

      {activeJobs.length > 0 && (
        <div className="space-y-3">
          <h3 className="text-sm font-semibold text-muted-foreground">Active</h3>
          {activeJobs.map(job => {
            const pct = Math.min(100, Math.max(0, Math.round(job.progress * 100)));
            const elapsed = formatElapsed(computeElapsedSeconds(job, nowMs));
            const isGpu = (job.device || "").toUpperCase().includes("GPU") || (job.device || "").toUpperCase().includes("CUDA");
            return (
              <Card key={job.id}>
                <CardContent className="py-4 space-y-3">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2 min-w-0">
                      {job.game_id && <Badge variant="outline">{job.game_id}</Badge>}
                      <span className="font-medium text-sm truncate">{job.source_video.split(/[/\\]/).pop()}</span>
                      {job.device && (
                        <Badge variant={isGpu ? "default" : "secondary"} className="text-[11px] shrink-0">
                          {job.device}
                        </Badge>
                      )}
                    </div>
                    <div className="flex items-center gap-3 shrink-0">
                      <span className="text-xs text-muted-foreground tabular-nums">
                        {job.clips_found} candidate{job.clips_found !== 1 ? "s" : ""} · {elapsed}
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

      {activeJobs.length === 0 && completedJobs.length === 0 && failedJobs.length === 0 && (
        <Card>
          <CardContent className="py-12 text-center text-muted-foreground">
            No processing jobs. Start a gaming session or drop a recording to process.
          </CardContent>
        </Card>
      )}

      {completedJobs.length > 0 && (
        <div className="space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-semibold text-muted-foreground">Completed</h3>
            <Button variant="ghost" size="sm" onClick={clearCompleted}>Clear All</Button>
          </div>
          {completedJobs.map(job => (
            <Card key={job.id} className="bg-muted/30">
              <CardContent className="py-3">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2 min-w-0">
                    {job.game_id && <Badge variant="outline">{job.game_id}</Badge>}
                    <span className="text-sm truncate">{job.source_video.split(/[/\\]/).pop()}</span>
                    {job.device && <Badge variant="secondary" className="text-[11px] shrink-0">{job.device}</Badge>}
                  </div>
                  <div className="flex items-center gap-2 text-xs shrink-0">
                    <span className="text-green-400">{job.clips_found} clips</span>
                    <Button variant="ghost" size="sm" onClick={() => navigate("/clips")}>View Clips</Button>
                    <Button variant="ghost" size="sm" onClick={() => deleteJob(job.id)}>Remove</Button>
                  </div>
                </div>
              </CardContent>
            </Card>
          ))}
        </div>
      )}

      {failedJobs.length > 0 && (
        <div className="space-y-3">
          <h3 className="text-sm font-semibold text-red-400">Failed</h3>
          {failedJobs.map(job => (
            <Card key={job.id} className="border-red-500/20">
              <CardContent className="py-3">
                <div className="flex items-center justify-between gap-2">
                  <div className="min-w-0">
                    <span className="text-sm truncate block">{job.source_video.split(/[/\\]/).pop()}</span>
                    <p className="text-xs text-red-400 mt-0.5">{job.error ?? "Unknown error"}</p>
                  </div>
                  <div className="flex gap-1 shrink-0">
                    <Button variant="outline" size="sm" onClick={() => retryJob(job)}>Retry</Button>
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
