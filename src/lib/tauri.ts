import { invoke } from "@tauri-apps/api/core";

function isTauriRuntime(): boolean {
  return (
    typeof window !== "undefined" &&
    ("__TAURI_INTERNALS__" in window || "__TAURI__" in window)
  );
}

export type DistributionClearScope = "scheduled" | "failed" | "posted" | "all";
export type ProcessingClearScope = "queued" | "completed" | "failed" | "all";

export interface DistributionEntryUpdates {
  scheduledAt?: string;
  status?: string;
  platform?: string;
}

export interface ClipMetadataUpdates {
  title?: string;
  gameId?: string;
  collectionTheme?: string;
  status?: string;
}

export interface CreateCompilationArgs {
  theme: string;
  gameId?: string | null;
  clipIds: string[];
  transition?: string;
  includeTitleCard?: boolean;
  titleCard?: string | null;
  titleCardDurationS?: number | null;
  titleCardStyle?: string | null;
  musicPath?: string | null;
  beatSync?: boolean;
  speedRamp?: boolean;
  springFx?: boolean;
  synthAudioFx?: boolean;
}

export interface CompilationResult {
  clip_id: string;
  output_path: string;
  clips_used: number;
  duration_ms: number;
  beat_synced?: boolean;
  bpm?: number;
  speed_ramped?: boolean;
  spring_fx?: boolean;
  synth_audio_fx?: boolean;
}

export interface VodBenchmarkFormatMetrics {
  format?: string;
  game_id?: string;
  creator_handle?: string;
  tiou_02?: number;
  tiou_03?: number;
  top1_peak_hit_rate?: number;
  peak1_hit_rate?: number;
  sample_count?: number;
  missed_signals?: Array<{
    signal?: string;
    label?: string;
    timestamp_s?: number;
    reason?: string;
    count?: number;
  }>;
  false_positives?: Array<{
    signal?: string;
    label?: string;
    timestamp_s?: number;
    reason?: string;
    count?: number;
  }>;
}

export interface VodBenchmarkResult {
  game_id?: string | null;
  creator_handles?: string[];
  overall?: {
    tiou_02?: number;
    tiou_03?: number;
    top1_peak_hit_rate?: number;
    peak1_hit_rate?: number;
    vods_evaluated?: number;
    segments_evaluated?: number;
  };
  tiou_02?: number;
  tiou_03?: number;
  top1_peak_hit_rate?: number;
  peak1_hit_rate?: number;
  by_format?: VodBenchmarkFormatMetrics[];
  by_game?: VodBenchmarkFormatMetrics[];
  results?: VodBenchmarkFormatMetrics[];
  forensics?: {
    missed_signals?: Array<{ signal?: string; label?: string; count?: number; reason?: string }>;
    false_positives?: Array<{ signal?: string; label?: string; count?: number; reason?: string }>;
    summary?: string;
  };
  missed_signals?: Array<{ signal?: string; label?: string; count?: number; reason?: string }>;
  false_positives?: Array<{ signal?: string; label?: string; count?: number; reason?: string }>;
  summary?: string;
}

export interface VodOptimizeProposal {
  game_id: string;
  current_version?: number;
  proposed_version?: number;
  changes_summary?: string;
  summary?: string;
  rationale?: string;
  diff_preview?: string;
  proposed_markdown?: string;
  proposed_content?: string;
  content?: string;
  weight_diff?:
    | Array<{ key: string; before?: number | string; after?: number | string; delta?: number | string }>
    | Record<string, { before?: number; after?: number; delta?: number }>;
  metrics_delta?: {
    tiou_02_before?: number;
    tiou_02_after?: number;
    tiou_03_before?: number;
    tiou_03_after?: number;
    top1_peak_before?: number;
    top1_peak_after?: number;
  };
}

export async function deleteDistributionEntry(entryId: string): Promise<void> {
  if (!isTauriRuntime()) {
    return;
  }
  await invoke<void>("delete_distribution_entry", { entryId });
}

export async function updateDistributionEntry(
  entryId: string,
  updates: DistributionEntryUpdates
): Promise<void> {
  if (!isTauriRuntime()) {
    return;
  }
  await invoke<void>("update_distribution_entry", {
    entryId,
    scheduledAt: updates.scheduledAt ?? null,
    status: updates.status ?? null,
    platform: updates.platform ?? null,
  });
}

export async function clearDistributionQueue(
  scope: DistributionClearScope
): Promise<number> {
  if (!isTauriRuntime()) {
    return 0;
  }
  return invoke<number>("clear_distribution_queue", { scope });
}

export async function updateClipMetadata(
  clipId: string,
  updates: ClipMetadataUpdates
): Promise<void> {
  if (!isTauriRuntime()) {
    return;
  }
  await invoke<void>("update_clip_metadata", {
    clipId,
    title: updates.title ?? null,
    gameId: updates.gameId ?? null,
    collectionTheme: updates.collectionTheme ?? null,
    status: updates.status ?? null,
  });
}

export async function deleteClipsBulk(
  clipIds: string[],
  deleteFiles: boolean = true
): Promise<number> {
  if (!isTauriRuntime()) {
    return clipIds.length;
  }
  return invoke<number>("delete_clips_bulk", {
    clipIds,
    deleteFiles,
  });
}

export async function deleteClipsBySourceVideo(
  sourceVideo: string,
  keepApproved: boolean = true
): Promise<number> {
  if (!isTauriRuntime()) {
    return 0;
  }
  return invoke<number>("delete_clips_by_source_video", {
    sourceVideo,
    keepApproved,
  });
}

export async function clearProcessingQueue(
  scope: ProcessingClearScope
): Promise<number> {
  if (!isTauriRuntime()) {
    return 0;
  }
  return invoke<number>("clear_processing_queue", { scope });
}

export async function runVodBenchmark(
  gameId?: string,
  creatorHandles?: string[]
): Promise<VodBenchmarkResult> {
  if (!isTauriRuntime()) {
    const handles = creatorHandles?.length ? creatorHandles : ["caedrel", "doublelift", "tgltn"];
    return {
      game_id: gameId ?? "all",
      creator_handles: handles,
      overall: {
        tiou_02: 0.74,
        tiou_03: 0.61,
        top1_peak_hit_rate: 0.82,
        vods_evaluated: handles.length,
        segments_evaluated: handles.length * 14,
      },
      by_format: [
        {
          format: "Standalone",
          game_id: gameId ?? "league",
          tiou_02: 0.79,
          tiou_03: 0.66,
          top1_peak_hit_rate: 0.86,
          sample_count: 18,
        },
        {
          format: "Montage",
          game_id: gameId ?? "pubg",
          tiou_02: 0.69,
          tiou_03: 0.56,
          top1_peak_hit_rate: 0.78,
          sample_count: 24,
        },
      ],
      forensics: {
        missed_signals: [
          {
            signal: "late_reaction_spike",
            count: 4,
            reason: "Creator reaction peaked 2.5s after clutch play end",
          },
          {
            signal: "low_volume_callout",
            count: 2,
            reason: "Calm comms during multi-kill suppressed audio score",
          },
        ],
        false_positives: [
          {
            signal: "lobby_banter_laugh",
            count: 3,
            reason: "High voice energy during queue/draft triggered standalone",
          },
          {
            signal: "scene_cut_transition",
            count: 2,
            reason: "Rapid replay transition spiked motion delta",
          },
        ],
        summary: "Browser mock benchmark — connect sidecar for live creator VOD forensics.",
      },
    };
  }
  return invoke<VodBenchmarkResult>("run_vod_benchmark", {
    gameId: gameId ?? null,
    creatorHandles: creatorHandles ?? null,
  });
}

export async function runVodOptimize(gameId: string): Promise<VodOptimizeProposal> {
  if (!isTauriRuntime()) {
    return {
      game_id: gameId,
      current_version: 1,
      proposed_version: 2,
      changes_summary:
        "Tightened lobby-banter audio penalty and expanded post-kill reaction window (+2.5s) based on creator VOD forensics.",
      diff_preview:
        "- audio_spike_window_s: 3.0\n+ audio_spike_window_s: 5.5\n- lobby_banter_penalty: 0.15\n+ lobby_banter_penalty: 0.35",
      proposed_markdown: `# ${gameId} Game Skill (VOD-Calibrated Draft)\n\n## Scoring Adjustments\n- Extend reaction capture window by +2.5s after combat peaks.\n- Down-weight high-energy audio when motion variance is flat (lobby/draft banter).\n`,
      weight_diff: [
        { key: "audio_scale", before: "1.00", after: "0.92", delta: "-0.08" },
        { key: "reaction_scale", before: "1.00", after: "1.18", delta: "+0.18" },
      ],
      metrics_delta: {
        tiou_02_before: 0.74,
        tiou_02_after: 0.81,
        tiou_03_before: 0.61,
        tiou_03_after: 0.69,
        top1_peak_before: 0.82,
        top1_peak_after: 0.89,
      },
    };
  }
  return invoke<VodOptimizeProposal>("run_vod_optimize", { gameId });
}

export async function createCompilation(
  args: CreateCompilationArgs
): Promise<CompilationResult> {
  if (!isTauriRuntime()) {
    return {
      clip_id: `mock-comp-${Date.now()}`,
      output_path: "mock_montage.mp4",
      clips_used: args.clipIds.length,
      duration_ms: args.clipIds.length * 4500,
      beat_synced: Boolean(args.beatSync),
      bpm: 128,
      speed_ramped: Boolean(args.speedRamp),
      spring_fx: Boolean(args.springFx),
      synth_audio_fx: Boolean(args.synthAudioFx),
    };
  }
  return invoke<CompilationResult>("build_themed_compilation", {
    theme: args.theme,
    gameId: args.gameId ?? null,
    clipIds: args.clipIds,
    transition: args.transition ?? "fade",
    includeTitleCard: args.includeTitleCard ?? false,
    titleCard: args.titleCard ?? null,
    titleCardDurationS: args.titleCardDurationS ?? null,
    titleCardStyle: args.titleCardStyle ?? null,
    musicPath: args.musicPath ?? null,
    beatSync: args.beatSync ?? false,
    speedRamp: args.speedRamp ?? false,
    springFx: args.springFx ?? false,
    synthAudioFx: args.synthAudioFx ?? false,
  });
}
