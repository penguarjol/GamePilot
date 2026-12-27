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

// ── v3.6 / v3.7 Whop Content Rewards & Clipping Platform ────────────────────

export interface WhopCampaign {
  id: string;
  brand_name: string;
  campaign_name: string;
  cpm_rate: number;
  currency: string;
  budget_total: number;
  budget_remaining: number;
  max_payout_per_clip: number;
  platforms_json?: string;
  platforms: string[];
  required_hashtags: string[] | string;
  required_tag: string;
  min_duration_s: number;
  max_duration_s: number;
  submission_window_min: number;
  require_transformative: boolean | number;
  status: string;
  whop_url: string;
  created_at: string;
}

export interface UpsertWhopCampaignArgs {
  id?: string | null;
  brandName: string;
  campaignName: string;
  cpmRate: number;
  currency?: string;
  budgetTotal?: number;
  budgetRemaining?: number;
  maxPayoutPerClip?: number;
  platforms?: string[];
  requiredHashtags?: string[] | string;
  requiredTag?: string;
  minDurationS?: number;
  maxDurationS?: number;
  submissionWindowMin?: number;
  requireTransformative?: boolean;
  status?: string;
  whopUrl?: string;
}

export interface WhopSubmission {
  id: string;
  campaign_id: string;
  clip_id: string | null;
  platform: string;
  post_url: string;
  posted_at: string;
  submitted_at: string | null;
  status: "pending_submit" | "submitted" | "verified" | "approved" | "paid" | "rejected" | string;
  views: number;
  estimated_payout: number;
  notes: string;
}

export interface CreateWhopSubmissionArgs {
  campaignId: string;
  clipId?: string | null;
  platform: string;
  postUrl: string;
  postedAt?: string | null;
  views?: number | null;
  notes?: string | null;
}

export interface UpdateWhopSubmissionArgs {
  id: string;
  status?: string | null;
  postUrl?: string | null;
  views?: number | null;
  notes?: string | null;
  submittedAt?: string | null;
}

export interface ValidateClipForWhopArgs {
  campaignId: string;
  clipId?: string | null;
  clipDurationS?: number | null;
  hasCaptions?: boolean;
  hasMemeOrSfx?: boolean;
  isVertical9x16?: boolean;
  captionText?: string | null;
  postedAt?: string | null;
}

export interface WhopComplianceCheckItem {
  key: string;
  label: string;
  passed: boolean;
  severity?: "error" | "warning" | "info" | string;
  detail: string;
}

export interface WhopPayoutEstimate {
  views: number;
  gross_payout: number;
  payout: number;
  capped: boolean;
}

export interface WhopComplianceReport {
  campaign_id?: string;
  clip_id?: string | null;
  passed: boolean;
  eligible: boolean;
  score: number;
  checks: WhopComplianceCheckItem[];
  payout_estimates: WhopPayoutEstimate[];
  missing_hashtags: string[];
  submission_deadline?: string | null;
  deadline_seconds_remaining?: number | null;
  deadline_expired?: boolean;
  summary?: string;
}

export interface WhopConnectionResult {
  connected: boolean;
  status: string;
  account_id?: string | null;
  username?: string | null;
  message: string;
}

export interface WhopExportResourceResult {
  resource: string;
  ok: boolean;
  export?: Record<string, unknown> | null;
  error?: string | null;
}

export interface WhopExportSyncResult {
  results: WhopExportResourceResult[];
  ok?: boolean;
  message?: string;
}

const MOCK_WHOP_CAMPAIGNS: WhopCampaign[] = [
  {
    id: "whop-camp-league-clutch",
    brand_name: "Riot Creator Rewards",
    campaign_name: "League & TFT Viral Moments",
    cpm_rate: 3.5,
    currency: "USD",
    budget_total: 25000,
    budget_remaining: 14200,
    max_payout_per_clip: 750,
    platforms_json: JSON.stringify(["tiktok", "youtube_shorts", "instagram_reels"]),
    platforms: ["tiktok", "youtube_shorts", "instagram_reels"],
    required_hashtags: ["#LeagueOfLegends", "#GamePilotClips", "#Gaming"],
    required_tag: "@riotgames",
    min_duration_s: 15,
    max_duration_s: 60,
    submission_window_min: 30,
    require_transformative: true,
    status: "active",
    whop_url: "https://whop.com/content-rewards/",
    created_at: new Date().toISOString(),
  },
  {
    id: "whop-camp-fps-hype",
    brand_name: "HyperX Clipping Club",
    campaign_name: "FPS Clutch & Meme Edits",
    cpm_rate: 4.25,
    currency: "USD",
    budget_total: 15000,
    budget_remaining: 8900,
    max_payout_per_clip: 500,
    platforms_json: JSON.stringify(["tiktok", "youtube_shorts"]),
    platforms: ["tiktok", "youtube_shorts"],
    required_hashtags: ["#FPS", "#Clutch", "#HyperX"],
    required_tag: "@hyperx",
    min_duration_s: 12,
    max_duration_s: 45,
    submission_window_min: 30,
    require_transformative: true,
    status: "active",
    whop_url: "https://whop.com/content-rewards/",
    created_at: new Date().toISOString(),
  },
];

let mockWhopCampaignStore: WhopCampaign[] = [...MOCK_WHOP_CAMPAIGNS];
let mockWhopSubmissionStore: WhopSubmission[] = [];

function normalizeHashtagArray(raw?: string[] | string | null): string[] {
  if (!raw) return [];
  if (Array.isArray(raw)) return raw.map((h) => h.trim()).filter(Boolean);
  return raw
    .split(/[\s,]+/)
    .map((h) => h.trim())
    .filter(Boolean);
}

export async function listWhopCampaigns(): Promise<WhopCampaign[]> {
  if (!isTauriRuntime()) {
    return [...mockWhopCampaignStore];
  }
  return invoke<WhopCampaign[]>("list_whop_campaigns");
}

export async function upsertWhopCampaign(
  args: UpsertWhopCampaignArgs
): Promise<WhopCampaign> {
  const platforms = args.platforms?.length
    ? args.platforms
    : ["tiktok", "youtube_shorts", "instagram_reels"];
  const hashtags = normalizeHashtagArray(args.requiredHashtags);

  if (!isTauriRuntime()) {
    const id = args.id?.trim() || `whop-camp-${Date.now()}`;
    const record: WhopCampaign = {
      id,
      brand_name: args.brandName,
      campaign_name: args.campaignName,
      cpm_rate: args.cpmRate,
      currency: args.currency ?? "USD",
      budget_total: args.budgetTotal ?? 10000,
      budget_remaining: args.budgetRemaining ?? args.budgetTotal ?? 10000,
      max_payout_per_clip: args.maxPayoutPerClip ?? 500,
      platforms_json: JSON.stringify(platforms),
      platforms,
      required_hashtags: hashtags,
      required_tag: args.requiredTag ?? "",
      min_duration_s: args.minDurationS ?? 15,
      max_duration_s: args.maxDurationS ?? 60,
      submission_window_min: args.submissionWindowMin ?? 30,
      require_transformative: args.requireTransformative ?? true,
      status: args.status ?? "active",
      whop_url: args.whopUrl ?? "",
      created_at: new Date().toISOString(),
    };
    const idx = mockWhopCampaignStore.findIndex((c) => c.id === id);
    if (idx >= 0) mockWhopCampaignStore[idx] = record;
    else mockWhopCampaignStore = [record, ...mockWhopCampaignStore];
    return record;
  }

  return invoke<WhopCampaign>("upsert_whop_campaign", {
    campaign: {
      id: args.id ?? null,
      brand_name: args.brandName,
      campaign_name: args.campaignName,
      cpm_rate: args.cpmRate,
      currency: args.currency ?? "USD",
      budget_total: args.budgetTotal ?? 0,
      budget_remaining: args.budgetRemaining ?? 0,
      max_payout_per_clip: args.maxPayoutPerClip ?? 500,
      platforms,
      required_hashtags: hashtags,
      required_tag: args.requiredTag ?? "",
      min_duration_s: args.minDurationS ?? 15,
      max_duration_s: args.maxDurationS ?? 60,
      submission_window_min: args.submissionWindowMin ?? 30,
      require_transformative: args.requireTransformative ?? true,
      status: args.status ?? "active",
      whop_url: args.whopUrl ?? "",
    },
  });
}

export async function deleteWhopCampaign(id: string): Promise<void> {
  if (!isTauriRuntime()) {
    mockWhopCampaignStore = mockWhopCampaignStore.filter((c) => c.id !== id);
    return;
  }
  await invoke<void>("delete_whop_campaign", { id });
}

export async function listWhopSubmissions(
  campaignId?: string
): Promise<WhopSubmission[]> {
  if (!isTauriRuntime()) {
    return campaignId
      ? mockWhopSubmissionStore.filter((s) => s.campaign_id === campaignId)
      : [...mockWhopSubmissionStore];
  }
  return invoke<WhopSubmission[]>("list_whop_submissions", {
    campaignId: campaignId ?? null,
  });
}

export async function createWhopSubmission(
  args: CreateWhopSubmissionArgs
): Promise<WhopSubmission> {
  if (!isTauriRuntime()) {
    const camp = mockWhopCampaignStore.find((c) => c.id === args.campaignId);
    const views = args.views ?? 0;
    const rawPayout = camp ? (views / 1000) * camp.cpm_rate : 0;
    const estimatedPayout = camp
      ? Math.min(camp.max_payout_per_clip || 500, Number(rawPayout.toFixed(2)))
      : 0;
    const record: WhopSubmission = {
      id: `whop-sub-${Date.now()}`,
      campaign_id: args.campaignId,
      clip_id: args.clipId ?? null,
      platform: args.platform,
      post_url: args.postUrl,
      posted_at: args.postedAt ?? new Date().toISOString(),
      submitted_at: null,
      status: "pending_submit",
      views,
      estimated_payout: estimatedPayout,
      notes: args.notes ?? "",
    };
    mockWhopSubmissionStore = [record, ...mockWhopSubmissionStore];
    return record;
  }
  return invoke<WhopSubmission>("create_whop_submission", {
    submission: {
      campaign_id: args.campaignId,
      clip_id: args.clipId ?? null,
      platform: args.platform,
      post_url: args.postUrl,
      posted_at: args.postedAt ?? null,
      views: args.views ?? 0,
      notes: args.notes ?? "",
    },
  });
}

export async function updateWhopSubmission(
  args: UpdateWhopSubmissionArgs
): Promise<WhopSubmission> {
  if (!isTauriRuntime()) {
    const idx = mockWhopSubmissionStore.findIndex((s) => s.id === args.id);
    if (idx >= 0) {
      const existing = mockWhopSubmissionStore[idx];
      const nextViews = args.views ?? existing.views;
      const camp = mockWhopCampaignStore.find((c) => c.id === existing.campaign_id);
      const nextPayout = camp
        ? Math.min(
            camp.max_payout_per_clip || 500,
            Number(((nextViews / 1000) * camp.cpm_rate).toFixed(2))
          )
        : existing.estimated_payout;
      const updated: WhopSubmission = {
        ...existing,
        status: args.status ?? existing.status,
        post_url: args.postUrl ?? existing.post_url,
        views: nextViews,
        estimated_payout: nextPayout,
        notes: args.notes ?? existing.notes,
        submitted_at:
          args.submittedAt ??
          (args.status === "submitted" && !existing.submitted_at
            ? new Date().toISOString()
            : existing.submitted_at),
      };
      mockWhopSubmissionStore[idx] = updated;
      return updated;
    }
    return {
      id: args.id,
      campaign_id: "",
      clip_id: null,
      platform: "tiktok",
      post_url: args.postUrl ?? "",
      posted_at: new Date().toISOString(),
      submitted_at: args.submittedAt ?? new Date().toISOString(),
      status: args.status ?? "submitted",
      views: args.views ?? 0,
      estimated_payout: 0,
      notes: args.notes ?? "",
    };
  }
  return invoke<WhopSubmission>("update_whop_submission", {
    id: args.id,
    status: args.status ?? null,
    postUrl: args.postUrl ?? null,
    views: args.views ?? null,
    notes: args.notes ?? null,
    submittedAt: args.submittedAt ?? null,
  });
}

export async function deleteWhopSubmission(id: string): Promise<void> {
  if (!isTauriRuntime()) {
    mockWhopSubmissionStore = mockWhopSubmissionStore.filter((s) => s.id !== id);
    return;
  }
  await invoke<void>("delete_whop_submission", { id });
}

export async function validateClipForWhop(
  args: ValidateClipForWhopArgs
): Promise<WhopComplianceReport> {
  if (!isTauriRuntime()) {
    const camp =
      mockWhopCampaignStore.find((c) => c.id === args.campaignId) ??
      MOCK_WHOP_CAMPAIGNS[0];
    const dur = args.clipDurationS ?? 26;
    const durOk = dur >= camp.min_duration_s && dur <= camp.max_duration_s;
    const verticalOk = Boolean(args.isVertical9x16 ?? true);
    const captionsOk = Boolean(args.hasCaptions ?? true);
    const memeOk = Boolean(args.hasMemeOrSfx ?? true);
    const requiredTags = normalizeHashtagArray(camp.required_hashtags);
    const captionLower = (args.captionText ?? "").toLowerCase();
    const missingHashtags = args.captionText
      ? requiredTags.filter((tag) => !captionLower.includes(tag.toLowerCase()))
      : [];
    const checks: WhopComplianceCheckItem[] = [
      {
        key: "vertical_9x16",
        label: "9:16 Vertical Framing",
        passed: verticalOk,
        severity: verticalOk ? "info" : "error",
        detail: verticalOk ? "Formatted for 9:16 short-form feeds" : "Switch export preset to 9:16",
      },
      {
        key: "duration_bounds",
        label: `Duration (${camp.min_duration_s}s–${camp.max_duration_s}s)`,
        passed: durOk,
        severity: durOk ? "info" : "error",
        detail: `${Math.round(dur)}s clip ${durOk ? "within campaign bounds" : "outside campaign bounds"}`,
      },
      {
        key: "captions",
        label: "Burned-In Captions",
        passed: captionsOk,
        severity: captionsOk ? "info" : "warning",
        detail: captionsOk ? "Kinetic captions enabled" : "Enable captions for transformative footprint",
      },
      {
        key: "transformative_meme",
        label: "Meme / SFX Transformative Edit",
        passed: memeOk,
        severity: memeOk ? "info" : "error",
        detail: memeOk ? "Peak-synced meme & SFX layer detected" : "Add 1+ meme overlay or SFX cue",
      },
    ];
    const passedCount = checks.filter((c) => c.passed).length;
    const score = Math.round((passedCount / checks.length) * 100);
    const cap = camp.max_payout_per_clip || 500;
    const makeEst = (views: number): WhopPayoutEstimate => {
      const gross = Number(((views / 1000) * camp.cpm_rate).toFixed(2));
      return {
        views,
        gross_payout: gross,
        payout: Math.min(cap, gross),
        capped: gross > cap,
      };
    };
    return {
      campaign_id: camp.id,
      clip_id: args.clipId ?? null,
      passed: passedCount === checks.length && missingHashtags.length === 0,
      eligible: passedCount === checks.length && missingHashtags.length === 0,
      score,
      checks,
      payout_estimates: [makeEst(10_000), makeEst(100_000), makeEst(1_000_000)],
      missing_hashtags: missingHashtags,
      submission_deadline: new Date(
        Date.now() + camp.submission_window_min * 60_000
      ).toISOString(),
      deadline_seconds_remaining: camp.submission_window_min * 60,
      deadline_expired: false,
      summary:
        passedCount === checks.length
          ? "Ready for Whop Content Rewards submission."
          : `${checks.length - passedCount} compliance check(s) need attention before posting.`,
    };
  }
  return invoke<WhopComplianceReport>("validate_clip_for_whop", {
    campaignId: args.campaignId,
    clipId: args.clipId ?? null,
    clipDurationS: args.clipDurationS ?? null,
    hasCaptions: args.hasCaptions ?? true,
    hasMemeOrSfx: args.hasMemeOrSfx ?? true,
    isVertical9x16: args.isVertical9x16 ?? true,
    captionText: args.captionText ?? null,
    postedAt: args.postedAt ?? null,
  });
}

export async function testWhopConnection(
  apiKey?: string,
  companyId?: string
): Promise<WhopConnectionResult> {
  if (!isTauriRuntime()) {
    const hasKey = Boolean(apiKey?.trim());
    return {
      connected: hasKey,
      status: hasKey ? "ok" : "missing_key",
      account_id: companyId?.trim() || (hasKey ? "biz_mock_gamepilot" : null),
      username: hasKey ? "gamepilot_clipper" : null,
      message: hasKey
        ? "Browser mock: Whop API key validated."
        : "Enter a Whop API key to test connection.",
    };
  }
  return invoke<WhopConnectionResult>("test_whop_connection", {
    apiKey: apiKey ?? null,
    companyId: companyId ?? null,
  });
}

export async function syncWhopExports(args?: {
  resources?: string[] | null;
}): Promise<WhopExportSyncResult> {
  const resources = args?.resources?.length ? args.resources : ["bounties", "bounty_submissions"];
  if (!isTauriRuntime()) {
    return {
      ok: true,
      results: resources.map((resource) => ({
        resource,
        ok: true,
        export: { id: `exp_mock_${resource}_${Date.now()}`, status: "queued" },
        error: null,
      })),
      message: `Browser mock: Synced ${resources.length} Whop export(s).`,
    };
  }
  return invoke<WhopExportSyncResult>("sync_whop_exports", {
    resources: args?.resources ?? null,
  });
}

// ── v3.6 / v3.7 Gemini & AI Provider Settings ───────────────────────────────

export type AiProviderMode = "local" | "gemini" | "hybrid";

export interface AiProviderSettings {
  mode: AiProviderMode | string;
  ai_provider: AiProviderMode | string;
  local_model: string;
  gemini_api_key: string;
  gemini_model: string;
  whop_api_key: string;
  whop_company_id: string;
}

export interface SaveAiProviderSettingsArgs {
  aiProvider: AiProviderMode | string;
  localModel?: string | null;
  geminiApiKey?: string | null;
  geminiModel?: string | null;
  whopApiKey?: string | null;
  whopCompanyId?: string | null;
}

export interface GeminiConnectionResult {
  connected: boolean;
  ok?: boolean;
  model: string;
  latency_ms?: number;
  message: string;
}

export interface BestLocalModelResult {
  recommended: string;
  recommended_model?: string;
  installed: string[];
  installed_models?: string[];
  reason?: string;
  ollama_reachable?: boolean;
}

let mockAiProviderSettings: AiProviderSettings = {
  mode: "local",
  ai_provider: "local",
  local_model: "qwen3.5:9b",
  gemini_api_key: "",
  gemini_model: "gemini-helium",
  whop_api_key: "",
  whop_company_id: "",
};

export async function getAiProviderSettings(): Promise<AiProviderSettings> {
  if (!isTauriRuntime()) {
    return { ...mockAiProviderSettings };
  }
  return invoke<AiProviderSettings>("get_ai_provider_settings");
}

export async function saveAiProviderSettings(
  args: SaveAiProviderSettingsArgs
): Promise<AiProviderSettings> {
  if (!isTauriRuntime()) {
    mockAiProviderSettings = {
      mode: args.aiProvider,
      ai_provider: args.aiProvider,
      local_model: args.localModel ?? mockAiProviderSettings.local_model,
      gemini_api_key: args.geminiApiKey ?? mockAiProviderSettings.gemini_api_key,
      gemini_model: args.geminiModel ?? mockAiProviderSettings.gemini_model,
      whop_api_key: args.whopApiKey ?? mockAiProviderSettings.whop_api_key,
      whop_company_id: args.whopCompanyId ?? mockAiProviderSettings.whop_company_id,
    };
    return { ...mockAiProviderSettings };
  }
  return invoke<AiProviderSettings>("save_ai_provider_settings", {
    settings: {
      mode: args.aiProvider,
      ai_provider: args.aiProvider,
      local_model: args.localModel ?? null,
      gemini_api_key: args.geminiApiKey ?? null,
      gemini_model: args.geminiModel ?? null,
      whop_api_key: args.whopApiKey ?? null,
      whop_company_id: args.whopCompanyId ?? null,
    },
  });
}

export async function testGeminiConnection(
  apiKey?: string,
  model: string = "gemini-helium"
): Promise<GeminiConnectionResult> {
  if (!isTauriRuntime()) {
    const hasKey = Boolean(apiKey?.trim());
    return {
      connected: hasKey,
      ok: hasKey,
      model,
      latency_ms: hasKey ? 210 : 0,
      message: hasKey
        ? `Browser mock: Connected to ${model} via Gemini Interactions API.`
        : "Enter a Gemini API key to test connection.",
    };
  }
  return invoke<GeminiConnectionResult>("test_gemini_connection", {
    apiKey: apiKey ?? null,
    model,
  });
}

export async function detectBestLocalModel(): Promise<BestLocalModelResult> {
  if (!isTauriRuntime()) {
    return {
      recommended: "qwen3.5:9b",
      recommended_model: "qwen3.5:9b",
      installed: ["qwen3.5:9b", "qwen3:8b"],
      installed_models: ["qwen3.5:9b", "qwen3:8b"],
      reason: "Browser mock: qwen3.5:9b fits cleanly inside 12 GB VRAM with strongest scoring calibration.",
      ollama_reachable: true,
    };
  }
  return invoke<BestLocalModelResult>("detect_best_local_model");
}

// ── v3.6 / v3.7 Auto-Meme & Soundboard Studio ───────────────────────────────

export interface MemeTemplateItem {
  id: string;
  name: string;
  category: string;
  default_text: string;
  hook_text?: string;
  default_timing?: "peak" | "start" | "end" | string;
  position?: "top" | "center" | "bottom" | string;
  duration_s?: number;
  recommended_sfx?: string;
  style?: string;
  accent?: string;
  description?: string;
}

export interface MemeSfxItem {
  id: string;
  name: string;
  category: string;
  duration_s: number;
  default_volume_db?: number;
  description?: string;
  procedural?: boolean;
}

export interface TrendingMemeCatalog {
  templates?: MemeTemplateItem[];
  meme_templates?: MemeTemplateItem[];
  sfx?: MemeSfxItem[];
  sfx_pack?: MemeSfxItem[];
  live_gifs?: Array<{ id: string; title: string; url: string; preview_url?: string }>;
  trending_sounds?: Array<{ id: string; title: string; artist?: string }>;
  source?: string;
}

export interface MemeHookBanner {
  text: string;
  start_s: number;
  end_s: number;
  style: string;
}

export interface MemeOverlayItem {
  id?: string;
  template_id: string;
  text: string;
  position: "top" | "center" | "bottom" | string;
  start_s: number;
  end_s: number;
  style: string;
}

export interface MemeSfxCue {
  id?: string;
  sfx_id: string;
  timestamp_s: number;
  volume_db: number;
  label?: string;
}

export interface AutoMemePlan {
  peak_s: number;
  duration_s: number;
  hook_banner: MemeHookBanner | null;
  meme_overlays: MemeOverlayItem[];
  sfx_cues: MemeSfxCue[];
  caption_style: string;
  vertical_9x16: boolean;
  whop_footprint_score: number;
  whop_transformative_checks?: string[];
  preset?: string;
  mood?: string;
  summary?: string;
}

export interface AutoPlanClipMemesArgs {
  videoPath: string;
  startMs?: number;
  endMs?: number | null;
  mood?: string;
  gameId?: string | null;
  transcript?: string | null;
  preset?: string;
  whopMode?: boolean;
}

export interface RenderAutoMemeClipArgs {
  videoPath: string;
  outputPath?: string | null;
  plan: AutoMemePlan;
  burnCaptions?: boolean;
  captionSegments?: Array<{ start: number; end: number; text: string }> | null;
  vertical9x16?: boolean;
  normalizeLufs?: boolean;
}

export interface RenderAutoMemeClipResult {
  ok?: boolean;
  output_path: string;
  duration_s?: number;
  vertical_9x16?: boolean;
  sfx_applied?: number;
  overlays_applied?: number;
  lufs_normalized?: boolean;
  file_size_bytes?: number;
  message?: string;
}

export const DEFAULT_TRENDING_MEME_TEMPLATES: MemeTemplateItem[] = [
  {
    id: "vine_boom",
    name: "Vine Boom",
    category: "reaction",
    default_text: "NO WAY THAT LANDED",
    default_timing: "peak",
    position: "center",
    duration_s: 1.6,
    recommended_sfx: "vine_boom",
    style: "impact_punch",
    accent: "amber",
    description: "Classic punch-zoom + bass boom at the exact peak frame.",
  },
  {
    id: "emotional_damage",
    name: "Emotional Damage",
    category: "funny",
    default_text: "EMOTIONAL DAMAGE",
    default_timing: "peak",
    position: "bottom",
    duration_s: 2.0,
    recommended_sfx: "bruh_bass",
    style: "red_stamp",
    accent: "rose",
    description: "Bold crimson stamp for brutal outplays or hilarious whiffs.",
  },
  {
    id: "clutch_god",
    name: "Clutch God",
    category: "hype",
    default_text: "1vX CLUTCH GOD",
    default_timing: "peak",
    position: "top",
    duration_s: 2.2,
    recommended_sfx: "riser_drop",
    style: "neon_badge",
    accent: "emerald",
    description: "Electric glow callout synced to the clutch kill confirmation.",
  },
  {
    id: "let_him_cook",
    name: "Let Him Cook",
    category: "hype",
    default_text: "WAIT... LET HIM COOK",
    default_timing: "start",
    position: "top",
    duration_s: 2.4,
    recommended_sfx: "whoosh_cut",
    style: "hook_pill",
    accent: "sky",
    description: "High-retention 0–2.5s opening hook that locks viewers in.",
  },
  {
    id: "cinema_absolute",
    name: "Absolute Cinema",
    category: "cinema",
    default_text: "ABSOLUTE CINEMA",
    default_timing: "end",
    position: "bottom",
    duration_s: 2.2,
    recommended_sfx: "victory_chime",
    style: "letterbox_gold",
    accent: "amber",
    description: "Widescreen letterbox payoff card for movie-worthy plays.",
  },
  {
    id: "gta_wasted",
    name: "GTA Wasted",
    category: "funny",
    default_text: "WASTED",
    default_timing: "peak",
    position: "center",
    duration_s: 2.0,
    recommended_sfx: "record_scratch",
    style: "wasted_banner",
    accent: "rose",
    description: "Iconic dark translucent ribbon when someone gets deleted.",
  },
  {
    id: "bruh_moment",
    name: "Bruh Moment",
    category: "funny",
    default_text: "BRUH MOMENT",
    default_timing: "peak",
    position: "bottom",
    duration_s: 1.8,
    recommended_sfx: "bruh_bass",
    style: "impact_punch",
    accent: "violet",
    description: "Deadpan reaction overlay for throws and lobby chaos.",
  },
  {
    id: "to_be_continued",
    name: "To Be Continued",
    category: "cinema",
    default_text: "TO BE CONTINUED →",
    default_timing: "end",
    position: "bottom",
    duration_s: 2.0,
    recommended_sfx: "record_scratch",
    style: "sepia_arrow",
    accent: "amber",
    description: "Cliffhanger freeze-frame banner for comedic endings.",
  },
  {
    id: "record_scratch",
    name: "Record Scratch",
    category: "funny",
    default_text: "YEP, THAT'S ME",
    default_timing: "start",
    position: "center",
    duration_s: 1.8,
    recommended_sfx: "record_scratch",
    style: "freeze_caption",
    accent: "sky",
    description: "Instant halt-and-narrate moment before disaster strikes.",
  },
  {
    id: "sigma_freeze",
    name: "Sigma Freeze",
    category: "hype",
    default_text: "ZERO HESITATION",
    default_timing: "peak",
    position: "center",
    duration_s: 1.6,
    recommended_sfx: "riser_drop",
    style: "mono_contrast",
    accent: "violet",
    description: "High-contrast cold edit callout on impossible flicks.",
  },
  {
    id: "nah_id_win",
    name: "Nah, I'd Win",
    category: "hype",
    default_text: "NAH, I'D WIN",
    default_timing: "start",
    position: "top",
    duration_s: 2.2,
    recommended_sfx: "whoosh_cut",
    style: "manga_bold",
    accent: "emerald",
    description: "Confident pre-fight callout that doubles clip rewatch rate.",
  },
  {
    id: "skibidi_brainrot_zoom",
    name: "Hyper Zoom Cut",
    category: "reaction",
    default_text: "CHAT IS THIS REAL?!",
    default_timing: "peak",
    position: "top",
    duration_s: 1.7,
    recommended_sfx: "airhorn_burst",
    style: "kinetic_pop",
    accent: "violet",
    description: "Fast punch-in caption bursts built for Shorts & TikTok.",
  },
];

export const DEFAULT_TRENDING_SFX_PACK: MemeSfxItem[] = [
  {
    id: "vine_boom",
    name: "Vine Boom",
    category: "impact",
    duration_s: 0.85,
    default_volume_db: -4,
    description: "Sub-bass thud synced to peak frame",
    procedural: true,
  },
  {
    id: "riser_drop",
    name: "Riser Drop",
    category: "hype",
    duration_s: 1.4,
    default_volume_db: -5,
    description: "Tension sweep into punchy bass drop",
    procedural: true,
  },
  {
    id: "whoosh_cut",
    name: "Whoosh",
    category: "transition",
    duration_s: 0.45,
    default_volume_db: -6,
    description: "Crisp stereo air whoosh for hook entry",
    procedural: true,
  },
  {
    id: "airhorn_burst",
    name: "Airhorn",
    category: "hype",
    duration_s: 0.9,
    default_volume_db: -7,
    description: "Classic MLG hype horn burst",
    procedural: true,
  },
  {
    id: "record_scratch",
    name: "Record Scratch",
    category: "funny",
    duration_s: 0.6,
    default_volume_db: -5,
    description: "Vinyl brake halt for comedic turns",
    procedural: true,
  },
  {
    id: "hitmarker_click",
    name: "Hitmarker",
    category: "impact",
    duration_s: 0.2,
    default_volume_db: -4,
    description: "Sharp FPS tick on headshot / kill",
    procedural: true,
  },
  {
    id: "bruh_bass",
    name: "Bruh Bass",
    category: "funny",
    duration_s: 0.75,
    default_volume_db: -5,
    description: "Low comedic brass groan",
    procedural: true,
  },
  {
    id: "victory_chime",
    name: "Victory Chime",
    category: "cinema",
    duration_s: 1.1,
    default_volume_db: -6,
    description: "Clean chord shimmer for clutch payoff",
    procedural: true,
  },
];

export async function getTrendingMemeCatalog(args?: {
  giphyApiKey?: string | null;
  scrapebadgerApiKey?: string | null;
}): Promise<TrendingMemeCatalog> {
  if (!isTauriRuntime()) {
    return {
      templates: DEFAULT_TRENDING_MEME_TEMPLATES,
      sfx: DEFAULT_TRENDING_SFX_PACK,
      live_gifs: [],
      trending_sounds: [],
      source: "bundled_offline",
    };
  }
  return invoke<TrendingMemeCatalog>("get_trending_meme_catalog", {
    giphyApiKey: args?.giphyApiKey ?? null,
    scrapebadgerApiKey: args?.scrapebadgerApiKey ?? null,
  });
}

export async function autoPlanClipMemes(
  args: AutoPlanClipMemesArgs
): Promise<AutoMemePlan> {
  if (!isTauriRuntime()) {
    const durationS = Math.max(
      8,
      Math.round(((args.endMs ?? 24000) - (args.startMs ?? 0)) / 1000)
    );
    const peakS = Number((durationS * 0.54).toFixed(1));
    const isFunny = args.mood === "funny" || args.preset === "funny_fail";
    const isWhop = Boolean(args.whopMode || args.preset === "whop_transformative");
    const hookText = isFunny
      ? "WAIT UNTIL YOU SEE WHAT HAPPENS..."
      : "WAIT... LET HIM COOK";
    const peakTemplate = isFunny ? "emotional_damage" : "clutch_god";
    const peakText = isFunny ? "EMOTIONAL DAMAGE" : "1vX CLUTCH GOD";
    return {
      peak_s: peakS,
      duration_s: durationS,
      hook_banner: {
        text: hookText,
        start_s: 0.2,
        end_s: Math.min(2.6, durationS * 0.28),
        style: "hook_pill",
      },
      meme_overlays: [
        {
          id: `ov-${Date.now()}-1`,
          template_id: peakTemplate,
          text: peakText,
          position: "top",
          start_s: Math.max(0.5, Number((peakS - 0.3).toFixed(1))),
          end_s: Math.min(durationS, Number((peakS + 1.8).toFixed(1))),
          style: isFunny ? "red_stamp" : "neon_badge",
        },
        {
          id: `ov-${Date.now()}-2`,
          template_id: "cinema_absolute",
          text: "ABSOLUTE CINEMA",
          position: "bottom",
          start_s: Math.max(peakS + 1.2, Number((durationS - 2.6).toFixed(1))),
          end_s: Number((durationS - 0.3).toFixed(1)),
          style: "letterbox_gold",
        },
      ],
      sfx_cues: [
        {
          id: `sfx-${Date.now()}-1`,
          sfx_id: "whoosh_cut",
          timestamp_s: 0.2,
          volume_db: -6,
          label: "Hook Whoosh",
        },
        {
          id: `sfx-${Date.now()}-2`,
          sfx_id: isFunny ? "vine_boom" : "riser_drop",
          timestamp_s: peakS,
          volume_db: -4,
          label: isFunny ? "Peak Vine Boom" : "Clutch Riser Drop",
        },
        {
          id: `sfx-${Date.now()}-3`,
          sfx_id: "hitmarker_click",
          timestamp_s: Number(Math.min(durationS - 0.5, peakS + 0.35).toFixed(1)),
          volume_db: -5,
          label: "Impact Hitmarker",
        },
      ],
      caption_style: isWhop ? "bold_hormozi" : "pop_impact",
      vertical_9x16: isWhop || args.preset !== "clean_16x9",
      whop_footprint_score: isWhop ? 94 : 88,
      whop_transformative_checks: [
        "Opening retention hook (0–2.5s)",
        "Peak-synced meme overlay + payoff card",
        "3 procedural SFX cues mixed to -14 LUFS",
        "Burned-in kinetic captions",
      ],
      preset: args.preset ?? "viral_meme",
      mood: args.mood ?? "auto",
      summary: `Detected reaction peak at ${peakS}s and synced hook, meme overlays, and SFX cues.`,
    };
  }
  return invoke<AutoMemePlan>("auto_plan_clip_memes", {
    videoPath: args.videoPath,
    startMs: args.startMs ?? 0,
    endMs: args.endMs ?? null,
    mood: args.mood ?? "auto",
    gameId: args.gameId ?? "generic",
    transcript: args.transcript ?? "",
    preset: args.preset ?? "viral_meme",
    whopMode: args.whopMode ?? false,
  });
}

export async function renderAutoMemeClip(
  args: RenderAutoMemeClipArgs
): Promise<RenderAutoMemeClipResult> {
  if (!isTauriRuntime()) {
    const cleanBase =
      args.videoPath
        .split(/[/\\]/)
        .pop()
        ?.replace(/\.[^.]+$/, "") || "clip";
    const suffix = args.vertical9x16 ? "_9x16_automeme.mp4" : "_16x9_automeme.mp4";
    return {
      ok: true,
      output_path: args.outputPath || `exports/${cleanBase}${suffix}`,
      duration_s: args.plan.duration_s,
      vertical_9x16: Boolean(args.vertical9x16),
      sfx_applied: args.plan.sfx_cues.length,
      overlays_applied: args.plan.meme_overlays.length,
      lufs_normalized: args.normalizeLufs ?? true,
      file_size_bytes: 6_420_000,
      message: "Browser mock render complete (H.264 + -14 LUFS).",
    };
  }
  return invoke<RenderAutoMemeClipResult>("render_auto_meme_clip", {
    videoPath: args.videoPath,
    outputPath: args.outputPath ?? null,
    plan: args.plan,
    burnCaptions: args.burnCaptions ?? true,
    captionSegments: args.captionSegments ?? null,
    vertical9x16: args.vertical9x16 ?? false,
    normalizeLufs: args.normalizeLufs ?? true,
  });
}

// ── v3.6 / v3.7 Trending Viral Calibration ──────────────────────────────────

export interface RunTrendingCalibrationArgs {
  gameId?: string | null;
  channels?: string[] | null;
}

export interface TrendingCalibrationResult {
  trending_benchmark: {
    sample_count?: number;
    median_duration_s?: number;
    p25_duration_s?: number;
    p75_duration_s?: number;
    top_channels?: string[];
    source?: string;
  };
  local_recreation: {
    tiou_02?: number;
    tiou_03?: number;
    duration_match_rate?: number;
    formats_evaluated?: number;
  };
  calibration_recommendations: {
    target_dur_s?: number;
    pre_pad_s?: number;
    post_pad_s?: number;
    signal_weights?: Record<string, number>;
    summary?: string;
  };
}

export async function runTrendingCalibration(
  args?: RunTrendingCalibrationArgs
): Promise<TrendingCalibrationResult> {
  if (!isTauriRuntime()) {
    return {
      trending_benchmark: {
        sample_count: 60,
        median_duration_s: 28.0,
        p25_duration_s: 19.0,
        p75_duration_s: 36.0,
        top_channels: args?.channels ?? ["caedrel", "tgltn"],
        source: "mock_offline",
      },
      local_recreation: {
        tiou_02: 0.95,
        tiou_03: 0.84,
        duration_match_rate: 0.91,
        formats_evaluated: 4,
      },
      calibration_recommendations: {
        target_dur_s: 28.0,
        pre_pad_s: 6.5,
        post_pad_s: 4.5,
        signal_weights: {
          audio: 0.25,
          motion: 0.28,
          scene: 0.15,
          reaction: 0.32,
        },
        summary: "Browser mock calibration aligned to trending 19–36s viral clip band.",
      },
    };
  }
  return invoke<TrendingCalibrationResult>("run_trending_calibration", {
    gameId: args?.gameId ?? null,
    channels: args?.channels ?? null,
  });
}
