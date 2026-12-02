import { useState, useEffect, useRef, useMemo, useCallback, type ReactNode } from "react";
import { invoke, convertFileSrc } from "@tauri-apps/api/core";
import { save } from "@tauri-apps/plugin-dialog";
import { useNavigate, useSearchParams } from "react-router-dom";
import { ChevronDown, ChevronRight, FolderOpen } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Separator } from "@/components/ui/separator";
import { Switch } from "@/components/ui/switch";
import type { Clip, KeyMoment, SegmentSource } from "@/types";

const BENTO_CARD = "bg-card/90 border-border/70 shadow-sm";

function EditorDrawer({
  id,
  title,
  open,
  onToggle,
  badge,
  masterToggle,
  children,
}: {
  id: string;
  title: string;
  open: boolean;
  onToggle: () => void;
  badge?: string | number;
  masterToggle?: {
    checked: boolean;
    onCheckedChange: (checked: boolean) => void;
    ariaLabel: string;
  };
  children: ReactNode;
}) {
  return (
    <div
      data-testid={id}
      className="rounded-xl border border-border/70 bg-card/90 shadow-sm overflow-hidden"
    >
      <div className="flex items-center justify-between gap-2 px-3 py-2 bg-muted/25 hover:bg-muted/40 transition-colors">
        <button
          type="button"
          data-testid={`${id}-toggle`}
          aria-expanded={open}
          onClick={onToggle}
          className="flex items-center gap-1.5 min-w-0 flex-1 text-left cursor-pointer"
        >
          {open ? (
            <ChevronDown className="h-3.5 w-3.5 text-muted-foreground shrink-0" />
          ) : (
            <ChevronRight className="h-3.5 w-3.5 text-muted-foreground shrink-0" />
          )}
          <span className="text-xs font-semibold truncate">{title}</span>
          {badge !== undefined && badge !== "" && badge !== 0 && (
            <Badge variant="secondary" className="text-[10px] h-4 px-1.5 tabular-nums shrink-0">
              {badge}
            </Badge>
          )}
        </button>
        {masterToggle && (
          <div className="shrink-0 flex items-center" onClick={(e) => e.stopPropagation()}>
            <Switch
              aria-label={masterToggle.ariaLabel}
              checked={masterToggle.checked}
              onCheckedChange={masterToggle.onCheckedChange}
            />
          </div>
        )}
      </div>
      {open && (
        <div className="p-3 space-y-3 border-t border-border/50">
          {children}
        </div>
      )}
    </div>
  );
}

const VOICE_PRESETS = [
  { id: "none", name: "Original" },
  { id: "deep", name: "Deep Voice" },
  { id: "chipmunk", name: "Chipmunk" },
  { id: "echo", name: "Echo" },
  { id: "reverb", name: "Reverb" },
  { id: "slowmo", name: "Slow-mo Voice" },
];

const CAPTION_STYLES = [
  { id: "bold", name: "Bold White" },
  { id: "bar", name: "Black Bar" },
  { id: "karaoke", name: "Karaoke" },
  { id: "hormozi", name: "One Word" },
];

const TRANSITIONS = [
  { id: "cut", name: "Hard Cut" },
  { id: "fade", name: "Crossfade" },
  { id: "wipe", name: "Wipe" },
  { id: "zoom", name: "Zoom Through" },
  { id: "glitch", name: "Glitch" },
];

const SPEEDS = [0.5, 0.75, 1.0, 1.25, 1.5, 2.0];

const VERTICAL_LAYOUTS = [
  { id: "center", name: "Center Crop" },
  { id: "blur_canvas", name: "Blur Canvas (Full HUD)" },
  { id: "split_focus", name: "Split Focus (HUD Inset)" },
] as const;

type VerticalLayout = (typeof VERTICAL_LAYOUTS)[number]["id"];

function isVerticalLayout(value: string): value is VerticalLayout {
  return value === "center" || value === "blur_canvas" || value === "split_focus";
}

const WATERMARK_POSITIONS = [
  { id: "bottom_right", name: "Bottom Right" },
  { id: "bottom_left", name: "Bottom Left" },
  { id: "top_right", name: "Top Right" },
  { id: "top_left", name: "Top Left" },
] as const;

const DEFAULT_MEME_TEXTS: Array<{ id: string; text: string; style: string }> = [
  { id: "wait_for_it", text: "WAIT FOR IT", style: "impact" },
  { id: "cooked", text: "COOKED", style: "impact" },
  { id: "clutch", text: "CLUTCH", style: "impact" },
  { id: "no_way", text: "NO WAY", style: "impact" },
  { id: "rip", text: "RIP", style: "impact" },
  { id: "diff", text: "DIFF", style: "impact" },
  { id: "1000_iq", text: "1000 IQ", style: "impact" },
];

const FAVORITES_STORAGE_KEY = "gamepilot_giphy_favorites_v1";

interface VfxPreset {
  id: string;
  label: string;
  description?: string;
  default_sfx?: string;
  default_duration_s?: number;
}

const DEFAULT_VFX_PRESETS: VfxPreset[] = [
  { id: "explosion", label: "Explosion", description: "Fiery burst blast", default_sfx: "explosion", default_duration_s: 0.85 },
  { id: "shockwave", label: "Shockwave", description: "Expanding impact ring", default_sfx: "vine_boom", default_duration_s: 0.75 },
  { id: "fire_sparks", label: "Fire Sparks", description: "Flying embers & sparks", default_sfx: "explosion", default_duration_s: 1.0 },
  { id: "confetti", label: "Confetti", description: "Victory confetti burst", default_sfx: "ding", default_duration_s: 1.4 },
  { id: "comic_boom", label: "Comic BOOM!", description: "Pop-art impact badge", default_sfx: "vine_boom", default_duration_s: 0.9 },
  { id: "screen_flash", label: "Screen Flash", description: "Full-frame impact flash", default_sfx: "mlg_hitmarker", default_duration_s: 0.45 },
  { id: "speed_lines", label: "Speed Lines", description: "Anime motion lines", default_sfx: "none", default_duration_s: 1.1 },
  { id: "glitch_hit", label: "Glitch Hit", description: "RGB chromatic hit", default_sfx: "mlg_hitmarker", default_duration_s: 0.6 },
];

const VFX_ICON_MAP: Record<string, string> = {
  explosion: "💥",
  shockwave: "⚡",
  fire_sparks: "✨",
  confetti: "🎉",
  comic_boom: "🗯️",
  screen_flash: "⚡",
  speed_lines: "💨",
  glitch_hit: "📺",
};

interface NativeAssetsResponse {
  builtin_meme_texts?: Array<{ id: string; text: string; style: string; color?: string }>;
  meme_texts?: Array<{ id: string; text: string; style: string }>;
  badges?: Array<{ id: string; label: string }>;
  vfx_presets?: VfxPreset[];
  local_vfx?: Array<{ name: string; path: string }>;
  vfx_dir?: string;
  local_stickers: Array<{ name: string; path: string }>;
  local_sfx: Array<{ name: string; path: string }>;
  local_music: Array<{ name: string; path: string }>;
  stickers_dir: string;
  sfx_dir: string;
  music_dir: string;
}

interface BrandPreset {
  id: string;
  name: string;
  watermark_text: string;
  watermark_pos: string;
  caption_style: string;
  vertical_layout: string;
  normalize_lufs: boolean;
  auto_duck_music: boolean;
  discord_fit: boolean;
}

interface ExportPackResult {
  pack_dir?: string;
  folder_path?: string;
  files?: string[];
  landscape_path?: string;
  vertical_path?: string;
  thumbnail_path?: string;
  caption?: string;
  caption_text?: string;
  hashtags?: string[];
}

interface GiphyFavoriteItem {
  id: string;
  kind: "gifs" | "stickers" | "text";
  title: string;
  url: string;
  preview: string;
}

function loadGiphyFavorites(): GiphyFavoriteItem[] {
  try {
    const raw = window.localStorage.getItem(FAVORITES_STORAGE_KEY);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter(
      (item): item is GiphyFavoriteItem =>
        typeof item === "object" &&
        item !== null &&
        typeof (item as GiphyFavoriteItem).id === "string" &&
        typeof (item as GiphyFavoriteItem).url === "string"
    );
  } catch {
    return [];
  }
}

function saveGiphyFavorites(items: GiphyFavoriteItem[]): void {
  try {
    window.localStorage.setItem(FAVORITES_STORAGE_KEY, JSON.stringify(items));
  } catch {
    /* ignore storage quota errors */
  }
}

interface AudioTrackItem {
  index: number;
  label: string;
  path: string;
  mean_db: number;
  default_volume: number;
  volume: number;
  muted: boolean;
}

interface CaptionSegment {
  start: number;
  end: number;
  text: string;
  speaker_id?: string;
}

interface SpeakerProfile {
  speaker_id: string;
  name: string;
  color: string;
}

const DEFAULT_SPEAKER_PROFILES: SpeakerProfile[] = [
  { speaker_id: "speaker_0", name: "You", color: "#22d3ee" },
  { speaker_id: "speaker_1", name: "Squadmate 1", color: "#facc15" },
  { speaker_id: "speaker_2", name: "Squadmate 2", color: "#34d399" },
  { speaker_id: "speaker_3", name: "Squadmate 3", color: "#fb7185" },
];

type OverlayEffect =
  | "none"
  | "pop_in"
  | "fade_out"
  | "fade_inout"
  | "shake"
  | "spin"
  | "explosion"
  | "shockwave"
  | "fire_sparks"
  | "confetti"
  | "comic_boom"
  | "screen_flash"
  | "glitch_hit";

type OverlayPairedSfx =
  | "none"
  | "explosion"
  | "vine_boom"
  | "airhorn"
  | "bruh"
  | "sad_violin"
  | "mlg_hitmarker"
  | "ding";

function toOverlayPairedSfx(val?: string): OverlayPairedSfx {
  if (
    val === "explosion" ||
    val === "vine_boom" ||
    val === "airhorn" ||
    val === "bruh" ||
    val === "sad_violin" ||
    val === "mlg_hitmarker" ||
    val === "ding"
  ) {
    return val;
  }
  return "none";
}

const OVERLAY_EFFECTS: Array<{ id: OverlayEffect; label: string }> = [
  { id: "none", label: "None" },
  { id: "pop_in", label: "Pop In" },
  { id: "fade_out", label: "Fade Away" },
  { id: "fade_inout", label: "Fade In & Out" },
  { id: "shake", label: "Shake" },
  { id: "spin", label: "Spin" },
  { id: "explosion", label: "Explosion Burst" },
  { id: "shockwave", label: "Shockwave" },
  { id: "fire_sparks", label: "Fire Sparks" },
  { id: "confetti", label: "Confetti" },
  { id: "comic_boom", label: "Comic Boom" },
  { id: "screen_flash", label: "Screen Flash" },
  { id: "glitch_hit", label: "Glitch Hit" },
];

const OVERLAY_PAIRED_SFX: Array<{ id: OverlayPairedSfx; label: string }> = [
  { id: "none", label: "None" },
  { id: "explosion", label: "Explosion Boom" },
  { id: "vine_boom", label: "Vine Boom" },
  { id: "airhorn", label: "Airhorn" },
  { id: "bruh", label: "Bruh" },
  { id: "sad_violin", label: "Sad Violin" },
  { id: "mlg_hitmarker", label: "Hitmarker" },
  { id: "ding", label: "Ding" },
];

interface CompositionOverlayItem {
  id: string;
  type: string;
  source: SegmentSource;
  x: number;
  y: number;
  scale: number;
  start_s: number;
  duration_s: number;
  effect: OverlayEffect;
  paired_sfx: OverlayPairedSfx;
}

interface ViralThumbnailVariant {
  style: string;
  label: string;
  path: string;
  peak_ms: number;
}

interface ViralThumbnailsResult {
  hook_text: string;
  variants: ViralThumbnailVariant[];
}

function isVisualOverlayItem(seg: CompositionOverlayItem): boolean {
  return (
    seg.source.type === "gif" ||
    seg.source.type === "sticker" ||
    seg.source.type === "image" ||
    seg.source.type === "text" ||
    seg.source.type === "vfx" ||
    seg.source.type === "local_vfx" ||
    seg.type === "vfx" ||
    seg.type === "local_vfx" ||
    seg.type === "meme_text" ||
    seg.type === "badge"
  );
}

function overlayDisplayLabel(seg: CompositionOverlayItem): string {
  if ("label" in seg.source && seg.source.label) return seg.source.label;
  if ("name" in seg.source && seg.source.name) return seg.source.name;
  if ("content" in seg.source && seg.source.content) return seg.source.content;
  if ("giphy_id" in seg.source && seg.source.giphy_id) return seg.source.giphy_id;
  if ("path" in seg.source && seg.source.path) {
    return seg.source.path.split(/[/\\]/).pop() || seg.type;
  }
  return seg.type;
}

function markerColor(type: string): string {
  const t = type.toLowerCase();
  if (t === "kill" || t === "multi_kill") return "bg-green-500";
  if (t === "death") return "bg-red-500";
  if (t === "reaction" || t === "whisper") return "bg-yellow-400";
  if (t === "audio_peak" || t === "audio") return "bg-orange-500";
  if (t === "motion") return "bg-purple-500";
  return "bg-blue-500";
}

function parseTranscriptSegments(raw: string | null | undefined): CaptionSegment[] {
  if (!raw) return [];
  try {
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

function AudioBrowser({
  onAdd,
  localSfx,
  sfxDir,
}: {
  onAdd: (source: SegmentSource) => void;
  localSfx: Array<{ name: string; path: string }>;
  sfxDir: string;
}) {
  const [tab, setTab] = useState<"sfx" | "trending" | "freesound">("sfx");
  const [sfxList, setSfxList] = useState<Array<{ id: string; name: string; path: string; size_kb: number }>>([]);
  const [trendingSounds, setTrendingSounds] = useState<Array<{ title: string; author?: string; artist?: string; rank?: number; user_count?: number; play_url: string }>>([]);
  const [freesoundQuery, setFreesoundQuery] = useState("gaming");
  const [freesoundList, setFreesoundList] = useState<Array<{ id: number; name: string; username: string; duration: number; previewUrl: string }>>([]);
  const [loading, setLoading] = useState(false);
  const [playingUrl, setPlayingUrl] = useState<string | null>(null);
  const previewAudioRef = useRef<HTMLAudioElement | null>(null);

  const stopPreviewAudio = useCallback(() => {
    const current = previewAudioRef.current;
    if (current) {
      current.onended = null;
      current.onerror = null;
      current.pause();
      try {
        current.currentTime = 0;
      } catch {
        /* ignore seek reset on unloaded stream */
      }
      current.src = "";
      previewAudioRef.current = null;
    }
    setPlayingUrl(null);
  }, []);

  const togglePreviewAudio = useCallback(
    (url: string, errorMessage = "Cannot play audio") => {
      if (!url) return;
      if (playingUrl === url && previewAudioRef.current) {
        stopPreviewAudio();
        return;
      }
      stopPreviewAudio();
      const audio = new Audio(url);
      previewAudioRef.current = audio;
      setPlayingUrl(url);
      audio.onended = () => {
        if (previewAudioRef.current === audio) {
          previewAudioRef.current = null;
          setPlayingUrl(null);
        }
      };
      audio.onerror = () => {
        if (previewAudioRef.current === audio) {
          previewAudioRef.current = null;
          setPlayingUrl(null);
        }
      };
      audio.play().catch(() => {
        if (previewAudioRef.current === audio) {
          previewAudioRef.current = null;
          setPlayingUrl(null);
        }
        toast.error(errorMessage);
      });
    },
    [playingUrl, stopPreviewAudio]
  );

  useEffect(() => {
    return () => {
      stopPreviewAudio();
    };
  }, [stopPreviewAudio]);

  const loadSfx = async () => {
    try {
      const result = await invoke<{ sounds: typeof sfxList }>("get_sfx_list");
      setSfxList(result.sounds || []);
    } catch { setSfxList([]); }
  };

  const loadTrending = async () => {
    setLoading(true);
    try {
      const key = await invoke<string | null>("get_preference", { key: "scrapebadger_api_key" }).catch(() => null);
      if (!key) { toast.error("Set ScrapeBadger API key in Settings first"); setLoading(false); return; }
      const result = await invoke<{ songs?: typeof trendingSounds }>("proxy_trending_sounds", { apiKey: key });
      setTrendingSounds(result.songs || []);
    } catch (e) { toast.error(`Failed to load trending: ${e}`); }
    setLoading(false);
  };

  const searchFreesound = async (q: string) => {
    setLoading(true);
    try {
      const key = await invoke<string | null>("get_preference", { key: "freesound_api_key" }).catch(() => null);
      if (!key) { toast.error("Set free Freesound API key in Settings first"); setLoading(false); return; }
      const res = await invoke<{ results?: Array<{ id: number; name: string; username: string; duration: number; previews?: Record<string, string> }> }>(
        "proxy_freesound",
        { query: q || "gaming sfx", apiKey: key }
      );
      setFreesoundList((res.results || []).map(r => ({
        id: r.id,
        name: r.name,
        username: r.username,
        duration: r.duration,
        previewUrl: r.previews?.["preview-hq-mp3"] || r.previews?.["preview-lq-mp3"] || "",
      })).filter(r => Boolean(r.previewUrl)));
    } catch (e) { toast.error(`Freesound error: ${e}`); }
    setLoading(false);
  };

  const addLocalAudio = async () => {
    try {
      const picked = await (await import("@tauri-apps/plugin-dialog")).open({
        multiple: false,
        filters: [{ name: "Audio", extensions: ["mp3", "wav", "m4a", "ogg", "flac"] }],
      });
      if (typeof picked === "string" && picked) {
        const name = picked.split(/[/\\]/).pop() || "Local Audio";
        onAdd({ type: "audio", path: picked, url: picked, name, artist: "Local File" });
        toast.success(`Added local audio "${name}" — click Apply & Render Preview to mix`);
      }
    } catch (e) { toast.error(`Audio import failed: ${e}`); }
  };

  useEffect(() => { loadSfx(); }, []);

  return (
    <div className="space-y-2">
      <div className="flex gap-1">
        <Button variant={tab === "sfx" ? "default" : "outline"} size="sm" className="text-xs flex-1" onClick={() => setTab("sfx")}>SFX</Button>
        <Button variant={tab === "trending" ? "default" : "outline"} size="sm" className="text-xs flex-1" onClick={() => { setTab("trending"); if (trendingSounds.length === 0) loadTrending(); }}>Trending</Button>
        <Button variant={tab === "freesound" ? "default" : "outline"} size="sm" className="text-xs flex-1" onClick={() => { setTab("freesound"); if (freesoundList.length === 0) searchFreesound(freesoundQuery); }}>Freesound</Button>
      </div>
      <Button variant="outline" size="sm" className="w-full text-xs h-7" onClick={addLocalAudio}>
        Import Local Audio / Music...
      </Button>

      {tab === "sfx" && (
        <div className="space-y-2">
          <div className="space-y-1 max-h-40 overflow-y-auto">
            {sfxList.length === 0 && localSfx.length === 0 && (
              <p className="text-xs text-muted-foreground">No sound effects loaded. Check clip processing status.</p>
            )}
            {sfxList.map(s => {
              const previewSrc = convertFileSrc(s.path);
              const isTrackPlaying = playingUrl === previewSrc;
              return (
                <div key={s.id} className="flex items-center justify-between bg-muted/50 rounded px-2 py-1">
                  <span className="text-xs truncate">{s.name}</span>
                  <div className="flex gap-1 shrink-0">
                    <Button
                      variant={isTrackPlaying ? "secondary" : "ghost"}
                      size="sm"
                      className="text-xs h-5 px-1"
                      onClick={() => togglePreviewAudio(previewSrc, "Cannot play audio")}
                    >
                      {isTrackPlaying ? "Stop" : "Play"}
                    </Button>
                    <Button variant="ghost" size="sm" className="text-xs h-5 px-1" onClick={() => { onAdd({ type: "sfx", preset_id: s.id, name: s.name }); toast.success(`Added ${s.name} — click Apply & Render Preview`); }}>Add</Button>
                  </div>
                </div>
              );
            })}
          </div>

          <div className="space-y-1 pt-1 border-t border-border/60">
            <div className="flex items-center justify-between">
              <span className="text-[11px] font-medium text-muted-foreground">Local SFX ({localSfx.length})</span>
              {sfxDir && (
                <Button variant="ghost" size="sm" className="text-[11px] h-5 px-1.5" onClick={() => invoke("shell_open", { path: sfxDir }).catch(() => {})}>
                  Open Folder
                </Button>
              )}
            </div>
            {localSfx.length === 0 ? (
              <p className="text-[11px] text-muted-foreground">Drop .wav or .mp3 files into your local SFX folder for instant zero-key sounds.</p>
            ) : (
              <div className="space-y-1 max-h-28 overflow-y-auto">
                {localSfx.map(s => {
                  const previewSrc = convertFileSrc(s.path);
                  const isTrackPlaying = playingUrl === previewSrc;
                  return (
                    <div key={s.path} className="flex items-center justify-between bg-muted/40 rounded px-2 py-1">
                      <span className="text-xs truncate">{s.name}</span>
                      <div className="flex gap-1 shrink-0">
                        <Button
                          variant={isTrackPlaying ? "secondary" : "ghost"}
                          size="sm"
                          className="text-xs h-5 px-1"
                          onClick={() => togglePreviewAudio(previewSrc, "Cannot play audio")}
                        >
                          {isTrackPlaying ? "Stop" : "Play"}
                        </Button>
                        <Button variant="ghost" size="sm" className="text-xs h-5 px-1" onClick={() => {
                          onAdd({ type: "audio", path: s.path, url: s.path, name: s.name, artist: "Local SFX" });
                          toast.success(`Added local SFX "${s.name}"`);
                        }}>Add</Button>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      )}

      {tab === "trending" && (
        <div className="space-y-1 max-h-48 overflow-y-auto">
          {loading && <p className="text-xs text-muted-foreground">Loading trending sounds...</p>}
          {!loading && trendingSounds.length === 0 && <p className="text-xs text-muted-foreground">No trending sounds. Set ScrapeBadger API key in Settings.</p>}
          {trendingSounds.map((s, i) => {
            const creator = s.author || s.artist || "TikTok Audio";
            const uses = typeof s.user_count === "number" ? `${(s.user_count / 1000).toFixed(0)}K uses` : "";
            const isTrackPlaying = playingUrl === s.play_url;
            return (
              <div key={i} className="flex items-center justify-between bg-muted/50 rounded px-2 py-1">
                <div className="min-w-0 flex-1">
                  <p className="text-xs font-medium truncate">{s.title}</p>
                  <p className="text-xs text-muted-foreground truncate">{creator}{uses ? ` · ${uses}` : ""}</p>
                </div>
                <div className="flex gap-1 shrink-0">
                  <Button
                    variant={isTrackPlaying ? "secondary" : "ghost"}
                    size="sm"
                    className="text-xs h-5 px-1"
                    onClick={() => togglePreviewAudio(s.play_url, "Cannot play preview stream")}
                  >
                    {isTrackPlaying ? "Stop" : "Play"}
                  </Button>
                  <Button variant="ghost" size="sm" className="text-xs h-5 px-1" onClick={() => { onAdd({ type: "audio", url: s.play_url, name: s.title, artist: creator }); toast.success(`Added "${s.title}" — click Apply & Render Preview`); }}>Add</Button>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {tab === "freesound" && (
        <div className="space-y-1.5">
          <div className="flex gap-1">
            <input
              type="text"
              className="flex-1 text-xs bg-muted border border-border rounded px-2 py-1"
              placeholder="Search free CC audio..."
              value={freesoundQuery}
              onChange={e => setFreesoundQuery(e.target.value)}
              onKeyDown={e => { if (e.key === "Enter") searchFreesound(freesoundQuery); }}
            />
            <Button variant="outline" size="sm" className="text-xs h-7" onClick={() => searchFreesound(freesoundQuery)}>Go</Button>
          </div>
          <div className="space-y-1 max-h-40 overflow-y-auto">
            {loading && <p className="text-xs text-muted-foreground">Searching Freesound...</p>}
            {!loading && freesoundList.length === 0 && <p className="text-xs text-muted-foreground">Set a free Freesound API key in Settings to search Creative Commons audio.</p>}
            {freesoundList.map(s => {
              const isTrackPlaying = playingUrl === s.previewUrl;
              return (
                <div key={s.id} className="flex items-center justify-between bg-muted/50 rounded px-2 py-1">
                  <div className="min-w-0 flex-1">
                    <p className="text-xs font-medium truncate">{s.name}</p>
                    <p className="text-[11px] text-muted-foreground truncate">{s.username} · {s.duration.toFixed(1)}s</p>
                  </div>
                  <div className="flex gap-1 shrink-0">
                    <Button
                      variant={isTrackPlaying ? "secondary" : "ghost"}
                      size="sm"
                      className="text-xs h-5 px-1"
                      onClick={() => togglePreviewAudio(s.previewUrl, "Cannot play audio")}
                    >
                      {isTrackPlaying ? "Stop" : "Play"}
                    </Button>
                    <Button variant="ghost" size="sm" className="text-xs h-5 px-1" onClick={() => { onAdd({ type: "audio", url: s.previewUrl, name: s.name, artist: s.username }); toast.success(`Added "${s.name}"`); }}>Add</Button>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}

function GiphyBrowser({
  onAdd,
  nativeAssets,
  memeText,
  memeTextStartS,
  onMemeTextChange,
  onMemeTextStartChange,
}: {
  onAdd: (source: SegmentSource) => void;
  nativeAssets: NativeAssetsResponse | null;
  memeText: string;
  memeTextStartS: number;
  onMemeTextChange: (text: string) => void;
  onMemeTextStartChange: (sec: number) => void;
}) {
  const [kind, setKind] = useState<"gifs" | "stickers" | "text" | "favorites">("gifs");
  const [query, setQuery] = useState("");
  const [offset, setOffset] = useState(0);
  const [results, setResults] = useState<Array<{ id: string; title: string; url: string; preview: string }>>([]);
  const [favorites, setFavorites] = useState<GiphyFavoriteItem[]>(loadGiphyFavorites);
  const [hasGiphyKey, setHasGiphyKey] = useState<boolean | null>(null);
  const [loading, setLoading] = useState(false);

  const memePresets = nativeAssets?.builtin_meme_texts?.length
    ? nativeAssets.builtin_meme_texts
    : nativeAssets?.meme_texts?.length
      ? nativeAssets.meme_texts
      : DEFAULT_MEME_TEXTS;
  const localStickers = nativeAssets?.local_stickers ?? [];
  const badges = nativeAssets?.badges ?? [];

  const toggleFavorite = (item: GiphyFavoriteItem) => {
    setFavorites(prev => {
      const exists = prev.some(f => f.id === item.id && f.url === item.url);
      const next = exists
        ? prev.filter(f => !(f.id === item.id && f.url === item.url))
        : [item, ...prev];
      saveGiphyFavorites(next);
      return next;
    });
  };

  const isFavorited = (id: string, url: string) => favorites.some(f => f.id === id && f.url === url);

  const search = async (
    q: string,
    mediaKind: "gifs" | "stickers" | "text" = kind === "favorites" ? "gifs" : kind,
    nextOffset = 0,
    append = false,
    silentIfNoKey = false
  ) => {
    setLoading(true);
    try {
      const key = await invoke<string | null>("get_preference", { key: "giphy_api_key" }).catch(() => null);
      if (!key) {
        setHasGiphyKey(false);
        setResults([]);
        if (!silentIfNoKey) {
          toast.error("Set GIPHY API key in Settings for cloud search, or use Native Meme Text & Local Stickers above");
        }
        setLoading(false);
        return;
      }
      setHasGiphyKey(true);
      type GiphyApiRes = {
        data?: Array<{
          id: string;
          title?: string;
          images?: { fixed_height?: { url?: string }; fixed_height_still?: { url?: string } };
        }>;
      };
      const result: GiphyApiRes =
        mediaKind === "text"
          ? await invoke<GiphyApiRes>("proxy_giphy_text", { apiKey: key, query: q || "gg" })
          : await invoke<GiphyApiRes>("proxy_giphy", {
              endpoint: q ? `${mediaKind}/search` : `${mediaKind}/trending`,
              query: q || "",
              apiKey: key,
              offset: nextOffset,
            });
      const mapped = (result.data || []).map(g => ({
        id: g.id,
        title: g.title || (mediaKind === "text" ? "Animated Text" : "GIF"),
        url: g.images?.fixed_height?.url || "",
        preview: g.images?.fixed_height_still?.url || g.images?.fixed_height?.url || "",
      })).filter(g => Boolean(g.url));
      setResults(prev => append ? [...prev, ...mapped] : mapped);
      setOffset(nextOffset);
    } catch (e) {
      if (!silentIfNoKey) toast.error(`GIPHY error: ${e}`);
    }
    setLoading(false);
  };

  useEffect(() => {
    if (kind !== "favorites") {
      search(query, kind, 0, false, true);
    }
  }, [kind]);

  const addGiphyItem = (
    item: { id: string; title: string; url: string },
    itemKind: "gifs" | "stickers" | "text"
  ) => {
    onAdd(
      itemKind === "stickers" || itemKind === "text"
        ? { type: "sticker", giphy_id: item.id, url: item.url }
        : { type: "gif", giphy_id: item.id, url: item.url, width: 320, height: 320 }
    );
    toast.success(`Added ${itemKind === "stickers" ? "Sticker" : itemKind === "text" ? "Animated Text" : "GIF"} "${item.title}" — click Apply & Render Preview`);
  };

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between">
        <span className="text-xs font-semibold">Stickers &amp; GIFs</span>
        <Badge variant="secondary" className="text-[10px]">Zero-Key Native</Badge>
      </div>

      {/* Zero-Key Native Animated Meme Text */}
      <div className="space-y-1.5 rounded-md bg-muted/40 border border-border/60 p-2">
        <div className="flex items-center justify-between">
          <span className="text-[11px] font-medium">Native Animated Meme Text</span>
          {memeText && (
            <Button variant="ghost" size="sm" className="h-5 px-1.5 text-[10px]" onClick={() => onMemeTextChange("")}>
              Clear
            </Button>
          )}
        </div>
        <div className="flex flex-wrap gap-1">
          {memePresets.map(m => {
            const active = memeText === m.text;
            return (
              <Button
                key={m.id}
                variant={active ? "default" : "outline"}
                size="sm"
                className="h-6 px-2 text-[11px] font-bold tracking-wide"
                onClick={() => {
                  const next = active ? "" : m.text;
                  onMemeTextChange(next);
                  if (next) toast.success(`Meme text "${next}" armed — click Apply & Render Preview`);
                }}
              >
                {m.text}
              </Button>
            );
          })}
        </div>
        <div className="flex gap-1.5 items-center pt-0.5">
          <input
            type="text"
            aria-label="Meme Text"
            className="flex-1 text-xs bg-background border border-border rounded px-2 py-1"
            placeholder="Custom impact text..."
            value={memeText}
            onChange={e => onMemeTextChange(e.target.value)}
          />
          <input
            type="number"
            aria-label="Meme Text Start (s)"
            min={0}
            step={0.5}
            className="w-16 text-xs bg-background border border-border rounded px-1.5 py-1 tabular-nums"
            title="Start time (seconds)"
            value={memeTextStartS}
            onChange={e => onMemeTextStartChange(Math.max(0, Number(e.target.value) || 0))}
          />
          {memeText.trim() && (
            <Button
              variant="outline"
              size="sm"
              className="h-7 px-2 text-[10px] shrink-0"
              title="Add as draggable overlay on canvas"
              onClick={() => {
                onAdd({ type: "text", content: memeText.trim(), style: "meme_text" });
                toast.success(`Added draggable meme text "${memeText.trim()}"`);
              }}
            >
              + Layer
            </Button>
          )}
        </div>
        {badges.length > 0 && (
          <div className="flex flex-wrap gap-1 pt-1">
            {badges.map(b => (
              <Badge
                key={b.id}
                variant="outline"
                className="text-[10px] cursor-pointer hover:bg-muted"
                onClick={() => {
                  onAdd({ type: "text", content: b.label, style: "badge" });
                  toast.success(`Added badge "${b.label}"`);
                }}
              >
                + {b.label}
              </Badge>
            ))}
          </div>
        )}
      </div>

      {/* Zero-Key Local Stickers */}
      <div className="space-y-1.5">
        <div className="flex items-center justify-between">
          <span className="text-[11px] font-medium text-muted-foreground">Local Stickers ({localStickers.length})</span>
          {nativeAssets?.stickers_dir && (
            <Button
              variant="ghost"
              size="sm"
              className="h-5 px-1.5 text-[11px]"
              onClick={() => invoke("shell_open", { path: nativeAssets.stickers_dir }).catch(() => {})}
            >
              Open Folder
            </Button>
          )}
        </div>
        {localStickers.length === 0 ? (
          <p className="text-[11px] text-muted-foreground">
            Drop PNG/GIF stickers into your local stickers folder for 0-key overlays.
          </p>
        ) : (
          <div className="grid grid-cols-3 gap-1 max-h-28 overflow-y-auto">
            {localStickers.map(st => (
              <div
                key={st.path}
                className="relative group cursor-pointer rounded overflow-hidden bg-muted/40 border border-border/50"
                title={st.name}
                onClick={() => {
                  onAdd({ type: "image", path: st.path });
                  toast.success(`Added local sticker "${st.name}"`);
                }}
              >
                <img src={convertFileSrc(st.path)} alt={st.name} className="w-full h-14 object-contain p-0.5" />
                <div className="pointer-events-none absolute inset-0 bg-black/50 opacity-0 group-hover:opacity-100 flex items-center justify-center transition-opacity">
                  <span className="text-white text-[10px]">Add</span>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      <Separator />

      {/* Optional GIPHY Cloud Browser (GIFs / Stickers / Text / Favorites) */}
      <div className="space-y-2">
        <div className="flex gap-1">
          <Button variant={kind === "gifs" ? "default" : "outline"} size="sm" className="text-xs flex-1 h-7 px-1.5" onClick={() => setKind("gifs")}>GIFs</Button>
          <Button variant={kind === "stickers" ? "default" : "outline"} size="sm" className="text-xs flex-1 h-7 px-1.5" onClick={() => setKind("stickers")}>Stickers</Button>
          <Button variant={kind === "text" ? "default" : "outline"} size="sm" className="text-xs flex-1 h-7 px-1.5" onClick={() => setKind("text")}>Text</Button>
          <Button variant={kind === "favorites" ? "default" : "outline"} size="sm" className="text-xs h-7 px-2" onClick={() => setKind("favorites")}>
            ★ {favorites.length}
          </Button>
        </div>

        {kind !== "favorites" && (
          <div className="flex gap-1">
            <input
              type="text"
              aria-label="Search GIPHY"
              className="flex-1 text-xs bg-muted border border-border rounded px-2 py-1"
              placeholder={kind === "stickers" ? "Search Stickers..." : kind === "text" ? "Search Animated Text..." : "Search GIFs..."}
              value={query}
              onChange={e => setQuery(e.target.value)}
              onKeyDown={e => { if (e.key === "Enter") search(query, kind, 0, false, false); }}
            />
            <Button variant="outline" size="sm" className="text-xs" onClick={() => search(query, kind, 0, false, false)}>Search</Button>
          </div>
        )}

        {kind === "favorites" ? (
          <div className="grid grid-cols-3 gap-1 max-h-44 overflow-y-auto">
            {favorites.length === 0 ? (
              <p className="col-span-3 text-xs text-muted-foreground">Click ★ on any GIPHY item to save it to local Favorites.</p>
            ) : (
              favorites.map(f => (
                <div
                  key={`fav-${f.id}-${f.url}`}
                  className="relative group cursor-pointer rounded overflow-hidden bg-muted/40"
                  onClick={() => addGiphyItem(f, f.kind)}
                >
                  <img src={f.preview || f.url} alt={f.title} className="w-full h-16 object-cover" />
                  <button
                    type="button"
                    aria-label={`Unfavorite ${f.title}`}
                    className="absolute top-0.5 right-0.5 bg-black/70 text-yellow-400 rounded px-1 text-[10px] leading-tight"
                    onClick={e => { e.stopPropagation(); toggleFavorite(f); }}
                  >
                    ★
                  </button>
                </div>
              ))
            )}
          </div>
        ) : (
          <>
            <div className="grid grid-cols-3 gap-1 max-h-44 overflow-y-auto">
              {loading && results.length === 0 && <p className="col-span-3 text-xs text-muted-foreground">Loading...</p>}
              {!loading && hasGiphyKey === false && (
                <p className="col-span-3 text-[11px] text-muted-foreground">
                  Optional: add a free GIPHY key in Settings for cloud GIFs, Stickers &amp; Text. Native Meme Text &amp; Local Stickers above work without a key.
                </p>
              )}
              {results.map(g => {
                const fav = isFavorited(g.id, g.url);
                return (
                  <div
                    key={`${g.id}-${g.url}`}
                    className="relative group cursor-pointer rounded overflow-hidden bg-muted/40"
                    onClick={() => addGiphyItem(g, kind)}
                  >
                    <img src={g.preview || g.url} alt={g.title} className="w-full h-16 object-cover" loading="lazy" />
                    <button
                      type="button"
                      aria-label={fav ? `Remove ${g.title} from favorites` : `Save ${g.title} to favorites`}
                      className={`absolute top-0.5 right-0.5 z-10 bg-black/70 rounded px-1 text-[10px] leading-tight ${fav ? "text-yellow-400" : "text-white/70 opacity-0 group-hover:opacity-100"}`}
                      onClick={e => {
                        e.stopPropagation();
                        toggleFavorite({ id: g.id, kind, title: g.title, url: g.url, preview: g.preview });
                      }}
                    >
                      {fav ? "★" : "☆"}
                    </button>
                    <div className="pointer-events-none absolute inset-0 bg-black/50 opacity-0 group-hover:opacity-100 flex items-center justify-center transition-opacity">
                      <span className="text-white text-xs">Add</span>
                    </div>
                  </div>
                );
              })}
            </div>
            {results.length > 0 && kind !== "text" && (
              <Button variant="ghost" size="sm" className="w-full text-xs h-6" disabled={loading} onClick={() => search(query, kind, offset + 20, true, false)}>
                {loading ? "Loading..." : "Load More"}
              </Button>
            )}
          </>
        )}
      </div>
    </div>
  );
}

export function ClipEditor() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const clipId = searchParams.get("clipId");
  const fromReview = searchParams.get("fromReview") === "1";
  const reviewGame = searchParams.get("reviewGame") || "";

  const [clip, setClip] = useState<Clip | null>(null);
  const [reviewActionBusy, setReviewActionBusy] = useState(false);
  const [moments, setMoments] = useState<KeyMoment[]>([]);
  const [compSegments, setCompSegments] = useState<CompositionOverlayItem[]>([]);
  const [selectedOverlayId, setSelectedOverlayId] = useState<string | null>(null);
  const [audioTracks, setAudioTracks] = useState<AudioTrackItem[]>([]);
  const [loadingTracks, setLoadingTracks] = useState(false);
  const [speakerProfiles, setSpeakerProfiles] = useState<SpeakerProfile[]>(DEFAULT_SPEAKER_PROFILES);

  const [thumbnailHook, setThumbnailHook] = useState("");
  const [generatingThumbnails, setGeneratingThumbnails] = useState(false);
  const [thumbnailVariants, setThumbnailVariants] = useState<ViralThumbnailVariant[]>([]);
  const [activeThumbnailPath, setActiveThumbnailPath] = useState<string | null>(null);

  const [viewMode, setViewMode] = useState<"original" | "ai" | "custom">("original");
  const [customPreviewPath, setCustomPreviewPath] = useState<string | null>(null);
  const [renderingPreview, setRenderingPreview] = useState(false);
  const [generatingAiEdit, setGeneratingAiEdit] = useState(false);

  const [format, setFormat] = useState<"16:9" | "9:16">("16:9");
  const [verticalLayout, setVerticalLayout] = useState<VerticalLayout>("center");
  const [cropX, setCropX] = useState(0.5);
  const [captionsOn, setCaptionsOn] = useState(true);
  const [trackSubject, setTrackSubject] = useState(true);
  const [voicePreset, setVoicePreset] = useState("none");
  const [captionStyle, setCaptionStyle] = useState("bold");
  const [transition, setTransition] = useState("cut");
  const [playbackSpeed, setPlaybackSpeed] = useState(1.0);
  const [trimStartOffset, setTrimStartOffset] = useState(0);
  const [trimEndOffset, setTrimEndOffset] = useState(0);
  const [currentTime, setCurrentTime] = useState(0);
  const [isPlaying, setIsPlaying] = useState(false);

  const [editedCaptions, setEditedCaptions] = useState<CaptionSegment[]>([]);
  const [captionsModified, setCaptionsModified] = useState(false);

  const [nativeAssets, setNativeAssets] = useState<NativeAssetsResponse | null>(null);
  const [brandPresets, setBrandPresets] = useState<BrandPreset[]>([]);
  const [selectedPresetId, setSelectedPresetId] = useState("");

  const [memeText, setMemeText] = useState("");
  const [memeTextStartS, setMemeTextStartS] = useState(0.5);

  const [musicPath, setMusicPath] = useState("");
  const [musicVolume, setMusicVolume] = useState(0.25);
  const [autoDuckMusic, setAutoDuckMusic] = useState(true);
  const [normalizeLufs, setNormalizeLufs] = useState(true);

  const [watermarkText, setWatermarkText] = useState("");
  const [watermarkPos, setWatermarkPos] = useState("bottom_right");
  const [discordFit, setDiscordFit] = useState(false);
  const [exportingPack, setExportingPack] = useState(false);
  const [lastExportPack, setLastExportPack] = useState<ExportPackResult | null>(null);

  const [exportCodec, setExportCodec] = useState<"h264" | "hevc">("h264");
  const [exportQuality, setExportQuality] = useState<"original" | "1080p" | "4k">("original");
  const [exporting, setExporting] = useState(false);

  // Live Effect Category Master Toggles (flipping OFF preserves config in state)
  const [vfxEnabled, setVfxEnabled] = useState(true);
  const [cameraShake, setCameraShake] = useState(true);
  const [sfxEnabled, setSfxEnabled] = useState(true);
  const [musicEnabled, setMusicEnabled] = useState(true);
  const [stickersEnabled, setStickersEnabled] = useState(true);
  const [watermarkEnabled, setWatermarkEnabled] = useState(true);

  // Independently collapsible Noir Bento accordion drawers
  const [openDrawers, setOpenDrawers] = useState<Record<
    "format" | "vfx" | "captions" | "audio" | "stickers" | "export",
    boolean
  >>({
    format: false,
    vfx: true,
    captions: false,
    audio: false,
    stickers: false,
    export: false,
  });

  const toggleDrawer = (key: "format" | "vfx" | "captions" | "audio" | "stickers" | "export") => {
    setOpenDrawers((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  const videoRef = useRef<HTMLVideoElement>(null);
  const overlayCanvasRef = useRef<HTMLDivElement>(null);
  const draggingOverlayRef = useRef<{ id: string; pointerId: number } | null>(null);
  // Multi-track synced HTMLAudioElement + Web Audio GainNode refs for real-time >100% boost!
  const audioCtxRef = useRef<AudioContext | null>(null);
  const trackNodesRef = useRef<Map<number, { el: HTMLAudioElement; gain: GainNode }>>(new Map());

  const vfxPresets = useMemo<VfxPreset[]>(
    () =>
      nativeAssets?.vfx_presets && nativeAssets.vfx_presets.length > 0
        ? nativeAssets.vfx_presets.map((p) => ({
            ...p,
            label: p.label || (p as unknown as { name?: string }).name || p.id,
          }))
        : DEFAULT_VFX_PRESETS,
    [nativeAssets?.vfx_presets]
  );

  const addToComposition = (source: SegmentSource) => {
    const id = crypto.randomUUID();
    const resolvedType =
      source.type === "text" && (source.style === "meme_text" || source.style === "badge")
        ? source.style
        : source.type;
    let item: CompositionOverlayItem;
    if (source.type === "vfx") {
      const preset =
        vfxPresets.find(p => p.id === source.preset_id) ??
        DEFAULT_VFX_PRESETS.find(p => p.id === source.preset_id);
      const isFullFrameVfx =
        source.preset_id === "screen_flash" ||
        source.preset_id === "speed_lines" ||
        source.preset_id === "glitch_hit";
      item = {
        id,
        type: "vfx",
        source,
        x: 0.5,
        y: 0.5,
        scale: isFullFrameVfx ? 0.9 : 0.35,
        start_s: Math.round(currentTime * 10) / 10,
        duration_s: preset?.default_duration_s ?? 0.85,
        effect: "none",
        paired_sfx: toOverlayPairedSfx(preset?.default_sfx),
      };
    } else if (source.type === "local_vfx") {
      item = {
        id,
        type: "local_vfx",
        source,
        x: 0.5,
        y: 0.5,
        scale: 0.45,
        start_s: Math.round(currentTime * 10) / 10,
        duration_s: 1.5,
        effect: "none",
        paired_sfx: "none",
      };
    } else {
      item = {
        id,
        type: resolvedType,
        source,
        x: 0.5,
        y: 0.35,
        scale: 0.28,
        start_s: Math.round(currentTime * 10) / 10,
        duration_s: 2.5,
        effect: "none",
        paired_sfx: "none",
      };
    }
    setCompSegments(prev => [...prev, item]);
    if (isVisualOverlayItem(item)) {
      setSelectedOverlayId(id);
      setViewMode(prev => (prev !== "original" ? "original" : prev));
    }
  };

  const updateOverlayItem = useCallback((id: string, patch: Partial<CompositionOverlayItem>) => {
    setCompSegments(prev => prev.map(seg => (seg.id === id ? { ...seg, ...patch } : seg)));
  }, []);

  useEffect(() => {
    invoke<NativeAssetsResponse>("list_native_assets")
      .then(res => setNativeAssets(res))
      .catch(() => {});
    invoke<BrandPreset[]>("list_brand_presets")
      .then(res => setBrandPresets(Array.isArray(res) ? res : []))
      .catch(() => {});
    invoke<SpeakerProfile[]>("list_speaker_profiles")
      .then(res => {
        if (Array.isArray(res) && res.length > 0) {
          setSpeakerProfiles(res);
        }
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    if (!clipId) return;
    setCustomPreviewPath(null);
    setViewMode("original");
    setTrimStartOffset(0);
    setTrimEndOffset(0);
    setLastExportPack(null);
    setCaptionsModified(false);
    setThumbnailVariants([]);
    setActiveThumbnailPath(null);

    invoke<Clip>("get_clip", { clipId }).then((c) => {
      setClip(c);
      const dur = Math.max(1, ((c.duration_ms ?? (c.end_time_ms - c.start_time_ms)) / 1000));
      setTrimEndOffset(Math.round(dur * 10) / 10);
      setEditedCaptions(parseTranscriptSegments(c.transcript_segments));
      setActiveThumbnailPath(c.thumbnail_path ?? null);
      if (c.edited_clip_path) {
        setViewMode("ai");
      }
    }).catch(() => {});

    invoke<Array<Record<string, unknown>>>("get_clip_signals", { clipId }).then(signals => {
      setMoments(signals.map(s => ({
        timestamp_ms: (s.timestamp_ms as number) ?? 0,
        type: ((s.signal_type as string) ?? "event") as KeyMoment["type"],
        label: (s.signal_data as string) ?? "",
        confidence: (s.signal_value as number) ?? 0,
        signals: [s.signal_type as string],
      })));
    }).catch(() => {});

    setLoadingTracks(true);
    invoke<{ tracks: Array<{ index: number; label: string; path: string; mean_db: number; default_volume: number }> }>(
      "get_clip_audio_tracks",
      { clipId }
    )
      .then((res) => {
        const list = (res?.tracks || []).map((t) => ({
          ...t,
          volume: t.default_volume ?? (t.index === 0 ? 1.0 : 0.0),
          muted: t.index !== 0 && (t.default_volume ?? 0) === 0,
        }));
        setAudioTracks(list);
      })
      .catch(() => setAudioTracks([]))
      .finally(() => setLoadingTracks(false));
  }, [clipId]);

  const useLiveMultiTrackMixer = audioTracks.length > 1 && viewMode === "original";

  // Build / tear down Web Audio mixer elements whenever audioTracks change
  useEffect(() => {
    const prevNodes = trackNodesRef.current;
    prevNodes.forEach(({ el }) => {
      el.pause();
      el.src = "";
    });
    prevNodes.clear();

    if (audioTracks.length <= 1) return;

    const AudioCtx = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
    if (!audioCtxRef.current && AudioCtx) {
      audioCtxRef.current = new AudioCtx();
    }
    const ctx = audioCtxRef.current;
    if (!ctx) return;

    for (const tr of audioTracks) {
      const el = new Audio();
      // MUST set crossOrigin BEFORE assigning src, otherwise WebView2 taints the media element and Web Audio outputs silence!
      el.crossOrigin = "anonymous";
      el.preload = "auto";
      el.src = convertFileSrc(tr.path);
      try {
        const src = ctx.createMediaElementSource(el);
        const gain = ctx.createGain();
        gain.gain.value = tr.muted ? 0 : tr.volume;
        src.connect(gain);
        gain.connect(ctx.destination);
        prevNodes.set(tr.index, { el, gain });
      } catch {
        // Fallback to native HTMLAudioElement volume if Web Audio fails
        el.volume = Math.max(0, Math.min(1, tr.muted ? 0 : tr.volume));
        prevNodes.set(tr.index, { el, gain: null as unknown as GainNode });
      }
    }

    return () => {
      prevNodes.forEach(({ el }) => {
        el.pause();
        el.src = "";
      });
      prevNodes.clear();
    };
  }, [audioTracks.map(t => `${t.index}:${t.path}`).join("|")]);

  // Update real-time GainNode values on slider/mute drag
  useEffect(() => {
    for (const tr of audioTracks) {
      const node = trackNodesRef.current.get(tr.index);
      if (node) {
        const targetVol = tr.muted ? 0 : tr.volume;
        if (node.gain) {
          node.gain.gain.value = targetVol;
        } else {
          node.el.volume = Math.max(0, Math.min(1, targetVol));
        }
      }
    }
  }, [audioTracks]);

  // Pause synced multi-track elements whenever leaving Original mode so audio never bleeds into rendered previews
  useEffect(() => {
    if (!useLiveMultiTrackMixer) {
      trackNodesRef.current.forEach(({ el }) => {
        el.pause();
      });
    }
  }, [useLiveMultiTrackMixer]);

  // Apply playbackRate to video & synced audio tracks
  useEffect(() => {
    if (videoRef.current) {
      videoRef.current.playbackRate = playbackSpeed;
    }
    trackNodesRef.current.forEach(({ el }) => {
      el.playbackRate = playbackSpeed;
    });
  }, [playbackSpeed]);

  const syncTracksToVideo = useCallback((action: "play" | "pause" | "seek") => {
    const v = videoRef.current;
    if (!v || !useLiveMultiTrackMixer) return;
    if (audioCtxRef.current && audioCtxRef.current.state === "suspended") {
      audioCtxRef.current.resume().catch(() => {});
    }
    trackNodesRef.current.forEach(({ el }) => {
      if (Math.abs(el.currentTime - v.currentTime) > 0.15 || action === "seek") {
        try { el.currentTime = v.currentTime; } catch {}
      }
      el.playbackRate = v.playbackRate;
      if (action === "play") {
        el.play().catch(() => {});
      } else if (action === "pause") {
        el.pause();
      }
    });
  }, [useLiveMultiTrackMixer]);

  const clipDurationSec = useMemo(() => {
    if (!clip) return 10;
    return Math.max(1, ((clip.duration_ms ?? (clip.end_time_ms - clip.start_time_ms)) / 1000));
  }, [clip]);

  const originalCaptionSegments = useMemo(
    () => parseTranscriptSegments(clip?.transcript_segments),
    [clip?.transcript_segments]
  );

  const speakerColorFor = useCallback(
    (speakerId?: string): string | undefined => {
      if (!speakerId) return undefined;
      return speakerProfiles.find(p => p.speaker_id === speakerId)?.color;
    },
    [speakerProfiles]
  );

  const activeCaption = useMemo(() => {
    if (!captionsOn || !clip || viewMode === "ai" || viewMode === "custom") {
      return { text: "", color: undefined as string | undefined };
    }
    const absSec = (clip.start_time_ms / 1000) + currentTime;
    const hit = editedCaptions.find(s => absSec >= s.start - 0.1 && absSec <= s.end + 0.15);
    if (!hit) return { text: "", color: undefined as string | undefined };
    const color = speakerColorFor(hit.speaker_id);
    if (captionStyle === "hormozi") {
      const words = hit.text.trim().split(/\s+/);
      if (words.length <= 1) return { text: hit.text.toUpperCase(), color };
      const span = Math.max(0.2, hit.end - hit.start);
      const frac = Math.min(0.999, Math.max(0, (absSec - hit.start) / span));
      return { text: words[Math.floor(frac * words.length)].toUpperCase(), color };
    }
    return { text: hit.text, color };
  }, [captionsOn, clip, viewMode, currentTime, editedCaptions, captionStyle, speakerColorFor]);

  const visualOverlays = useMemo(
    () =>
      compSegments.filter((seg) => {
        if (!isVisualOverlayItem(seg)) return false;
        const isVfx = seg.source.type === "vfx" || seg.source.type === "local_vfx";
        if (isVfx && !vfxEnabled) return false;
        if (!isVfx && !stickersEnabled) return false;
        return true;
      }),
    [compSegments, vfxEnabled, stickersEnabled]
  );

  const selectedOverlay = useMemo(
    () => visualOverlays.find(o => o.id === selectedOverlayId) ?? visualOverlays[0] ?? null,
    [visualOverlays, selectedOverlayId]
  );

  const activePath =
    viewMode === "custom" && customPreviewPath ? customPreviewPath :
    viewMode === "ai" && clip?.edited_clip_path ? clip.edited_clip_path :
    clip?.clip_path ? clip.clip_path :
    clip?.source_video;

  const hasExtractedClip = Boolean(
    (viewMode === "custom" && customPreviewPath) ||
    (viewMode === "ai" && clip?.edited_clip_path) ||
    clip?.clip_path
  );
  const videoSrc = activePath ? convertFileSrc(activePath) : undefined;

  const effectiveTrimRangeMs = () => {
    if (!clip) return { startMs: 0, endMs: 0 };
    const startMs = clip.start_time_ms + Math.round(trimStartOffset * 1000);
    const endMs = Math.max(
      startMs + 1000,
      clip.start_time_ms + Math.round((trimEndOffset > trimStartOffset ? trimEndOffset : clipDurationSec) * 1000)
    );
    return { startMs, endMs };
  };

  const trackVolumesPayload = () =>
    audioTracks.length > 0
      ? audioTracks.map(t => ({ index: t.index, volume: t.volume, muted: t.muted }))
      : undefined;

  const isTrimmed = trimStartOffset > 0 || (trimEndOffset > 0 && trimEndOffset < clipDurationSec - 0.1);

  const buildStudioOptions = (overrideVoice?: string) => {
    const { startMs, endMs } = effectiveTrimRangeMs();
    const activeOverlays = compSegments
      .filter((s) => {
        if (s.source.type === "vfx" || s.source.type === "local_vfx") return vfxEnabled;
        if (s.source.type === "sfx" || s.source.type === "audio") return sfxEnabled;
        if (
          s.source.type === "gif" ||
          s.source.type === "sticker" ||
          s.source.type === "image" ||
          s.source.type === "text"
        ) {
          return stickersEnabled;
        }
        return true;
      })
      .map((s) => {
        const pairedSfx = sfxEnabled ? s.paired_sfx : "none";
        if (s.source.type === "vfx") {
          return {
            type: "vfx",
            preset_id: s.source.preset_id,
            vfx_preset: s.source.preset_id,
            x: s.x,
            y: s.y,
            scale: s.scale,
            start_s: s.start_s,
            duration_s: s.duration_s,
            effect: s.effect,
            paired_sfx: pairedSfx,
            camera_shake: cameraShake,
          };
        }
        if (s.source.type === "local_vfx") {
          return {
            type: "local_vfx",
            path: s.source.path,
            name: s.source.name,
            x: s.x,
            y: s.y,
            scale: s.scale,
            start_s: s.start_s,
            duration_s: s.duration_s,
            effect: s.effect,
            paired_sfx: pairedSfx,
            camera_shake: cameraShake,
          };
        }
        return {
          ...s.source,
          x: s.x,
          y: s.y,
          scale: s.scale,
          start_s: s.start_s,
          duration_s: s.duration_s,
          effect: s.effect,
          paired_sfx: pairedSfx,
        };
      });

    return {
      vertical_layout: verticalLayout,
      crop_x: cropX,
      caption_style: captionStyle,
      caption_segments: captionsOn ? editedCaptions : [],
      speaker_profiles: speakerProfiles,
      voice_mod: overrideVoice ?? voicePreset,
      transition,
      playback_speed: playbackSpeed,
      camera_shake: vfxEnabled && cameraShake,
      track_volumes: trackVolumesPayload(),
      overlays: activeOverlays,
      trim_start_ms: isTrimmed ? startMs : undefined,
      trim_end_ms: isTrimmed ? endMs : undefined,
      music_path: musicEnabled && musicPath.trim() ? musicPath.trim() : undefined,
      music_volume: musicEnabled && musicPath.trim() ? musicVolume : undefined,
      auto_duck_music: autoDuckMusic,
      normalize_lufs: normalizeLufs,
      discord_fit: discordFit,
      watermark_text: watermarkEnabled && watermarkText.trim() ? watermarkText.trim() : undefined,
      watermark_pos: watermarkPos,
      meme_text: stickersEnabled && memeText.trim() ? memeText.trim() : undefined,
      meme_text_start_s: stickersEnabled && memeText.trim() ? memeTextStartS : undefined,
    };
  };

  const updateCaptionText = (index: number, nextText: string) => {
    setEditedCaptions(prev => prev.map((seg, i) => (i === index ? { ...seg, text: nextText } : seg)));
    setCaptionsModified(true);
  };

  const updateCaptionSpeaker = (index: number, speakerId: string) => {
    setEditedCaptions(prev =>
      prev.map((seg, i) => (i === index ? { ...seg, speaker_id: speakerId || undefined } : seg))
    );
    setCaptionsModified(true);
  };

  const addManualCaption = () => {
    if (!clip) return;
    const baseSec = Math.round(((clip.start_time_ms / 1000) + currentTime) * 10) / 10;
    const defaultSpeakerId = speakerProfiles[0]?.speaker_id ?? "speaker_0";
    setEditedCaptions(prev => [...prev, { start: baseSec, end: baseSec + 2.0, text: "", speaker_id: defaultSpeakerId }]);
    setCaptionsModified(true);
  };

  const resetCaptions = () => {
    setEditedCaptions(originalCaptionSegments);
    setCaptionsModified(false);
    toast.info("Restored original Whisper captions");
  };

  const handleGenerateThumbnails = async () => {
    if (!clip || generatingThumbnails) return;
    setGeneratingThumbnails(true);
    toast.info("Generating 3 AI viral thumbnail variants...");
    try {
      const payload: { clipId: string; hookText?: string } = { clipId: clip.id };
      if (thumbnailHook.trim()) {
        payload.hookText = thumbnailHook.trim();
      }
      const res = await invoke<ViralThumbnailsResult>("generate_viral_thumbnails", payload);
      const variants = Array.isArray(res?.variants) ? res.variants : [];
      setThumbnailVariants(variants);
      if (res?.hook_text && !thumbnailHook.trim()) {
        setThumbnailHook(res.hook_text);
      }
      if (variants.length > 0) {
        toast.success(`Generated ${variants.length} viral thumbnail variants`);
      } else {
        toast.info("No thumbnail variants returned");
      }
    } catch (e) {
      toast.error(`Thumbnail generation failed: ${e}`);
    } finally {
      setGeneratingThumbnails(false);
    }
  };

  const handleSelectThumbnail = async (variant: ViralThumbnailVariant) => {
    if (!clip) return;
    try {
      const res = await invoke<{ clip_id: string; thumbnail_path: string }>("set_clip_thumbnail", {
        clipId: clip.id,
        thumbnailPath: variant.path,
      });
      const chosen = res?.thumbnail_path || variant.path;
      setActiveThumbnailPath(chosen);
      setClip(prev => (prev ? { ...prev, thumbnail_path: chosen } : prev));
      toast.success(`Set "${variant.label}" as clip cover thumbnail`);
    } catch (e) {
      toast.error(`Failed to set thumbnail: ${e}`);
    }
  };

  const handleOverlayPointerDown = (e: React.PointerEvent<HTMLDivElement>, overlayId: string) => {
    e.stopPropagation();
    e.preventDefault();
    try {
      e.currentTarget.setPointerCapture(e.pointerId);
    } catch {
      /* ignore if capture unsupported */
    }
    setSelectedOverlayId(overlayId);
    draggingOverlayRef.current = { id: overlayId, pointerId: e.pointerId };
  };

  const handleOverlayPointerMove = (e: React.PointerEvent<HTMLDivElement>, overlayId: string) => {
    if (draggingOverlayRef.current?.id !== overlayId || !overlayCanvasRef.current) return;
    e.stopPropagation();
    const rect = overlayCanvasRef.current.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;
    const nx = Math.min(0.95, Math.max(0.05, (e.clientX - rect.left) / rect.width));
    const ny = Math.min(0.95, Math.max(0.05, (e.clientY - rect.top) / rect.height));
    updateOverlayItem(overlayId, {
      x: Math.round(nx * 1000) / 1000,
      y: Math.round(ny * 1000) / 1000,
    });
  };

  const handleOverlayPointerUp = (e: React.PointerEvent<HTMLDivElement>, overlayId: string) => {
    if (draggingOverlayRef.current?.id !== overlayId) return;
    e.stopPropagation();
    try {
      if (e.currentTarget.hasPointerCapture(e.pointerId)) {
        e.currentTarget.releasePointerCapture(e.pointerId);
      }
    } catch {
      /* ignore */
    }
    draggingOverlayRef.current = null;
  };

  const pickBackgroundMusic = async () => {
    try {
      const picked = await (await import("@tauri-apps/plugin-dialog")).open({
        multiple: false,
        filters: [{ name: "Music", extensions: ["mp3", "wav", "m4a", "ogg", "flac"] }],
      });
      if (typeof picked === "string" && picked) {
        setMusicPath(picked);
        const name = picked.split(/[/\\]/).pop() || "Music Track";
        toast.success(`Selected background music "${name}"`);
      }
    } catch (e) {
      toast.error(`Music selection failed: ${e}`);
    }
  };

  const applyBrandPreset = (presetId: string) => {
    setSelectedPresetId(presetId);
    const preset = brandPresets.find(p => p.id === presetId);
    if (!preset) return;
    setWatermarkText(preset.watermark_text || "");
    if (preset.watermark_pos) setWatermarkPos(preset.watermark_pos);
    if (preset.caption_style) setCaptionStyle(preset.caption_style);
    if (isVerticalLayout(preset.vertical_layout)) {
      setVerticalLayout(preset.vertical_layout);
      if (preset.vertical_layout !== "center") setFormat("9:16");
    }
    setNormalizeLufs(Boolean(preset.normalize_lufs));
    setAutoDuckMusic(Boolean(preset.auto_duck_music));
    setDiscordFit(Boolean(preset.discord_fit));
    toast.success(`Applied brand preset "${preset.name}"`);
  };

  const handleRenderPreview = async (overrideVoice?: string) => {
    if (!clip) return;
    setRenderingPreview(true);
    toast.info("Rendering real-time H.264 preview with your effects...");
    try {
      const { startMs, endMs } = effectiveTrimRangeMs();
      const result = await invoke<{ preview_path: string }>("render_clip_preview", {
        options: {
          video_path: clip.source_video,
          start_ms: startMs,
          end_ms: endMs,
          vertical_crop: format === "9:16",
          burn_captions: captionsOn,
          codec: "h264",
          quality: "original",
          ...buildStudioOptions(overrideVoice),
        },
      });
      if (result?.preview_path) {
        setCustomPreviewPath(result.preview_path);
        setViewMode("custom");
        toast.success("Effects preview ready");
      }
    } catch (e) {
      toast.error(`Preview failed: ${e}`);
    } finally {
      setRenderingPreview(false);
    }
  };

  const handleGenerateAiEdit = async () => {
    if (!clip || generatingAiEdit) return;
    setGeneratingAiEdit(true);
    toast.info("Rendering AI-recommended edit...");
    try {
      const res = await invoke<{ edited_clip_path: string }>("generate_ai_edit", { clipId: clip.id });
      if (res?.edited_clip_path) {
        setClip(prev => prev ? { ...prev, edited_clip_path: res.edited_clip_path } : prev);
        setViewMode("ai");
        toast.success("AI Edit ready");
      }
    } catch (e) {
      toast.error(`AI Edit failed: ${e}`);
    } finally {
      setGeneratingAiEdit(false);
    }
  };

  const handleExport = async () => {
    if (!clip?.source_video) return;
    try {
      const safeTitle = (clip.title ?? "clip").replace(/[^a-zA-Z0-9_-]+/g, "_");
      const outPath = await save({
        defaultPath: `${safeTitle}_export.mp4`,
        filters: [{ name: "Video", extensions: ["mp4"] }],
      });
      if (!outPath) return;
      setExporting(true);
      toast.info("Exporting clip via FFmpeg...");
      const { startMs, endMs } = effectiveTrimRangeMs();
      await invoke("export_clip", {
        videoPath: clip.source_video,
        startMs,
        endMs,
        outputPath: outPath,
        verticalCrop: format === "9:16",
        burnCaptions: captionsOn,
        extraOptions: {
          ...buildStudioOptions(),
          codec: exportCodec,
          quality: exportQuality,
        },
      });
      toast.success(`Exported to ${outPath}`);
    } catch (e) {
      toast.error(`Export failed: ${e}`);
    } finally {
      setExporting(false);
    }
  };

  const handleExportReadyPack = async () => {
    if (!clip || exportingPack) return;
    setExportingPack(true);
    toast.info("Exporting Ready-to-Post Pack (16:9 + 9:16 + peak thumbnail)...");
    try {
      const res = await invoke<ExportPackResult>("export_ready_pack", {
        clipId: clip.id,
        outputDir: null,
        presetId: selectedPresetId || null,
      });
      setLastExportPack(res);
      const packDir = res.pack_dir || res.folder_path || "";
      const captionStr = res.caption || res.caption_text || "";
      const copyBlob = captionStr || (res.hashtags || []).join(" ");
      if (copyBlob && navigator.clipboard?.writeText) {
        navigator.clipboard.writeText(copyBlob).catch(() => {});
      }
      toast.success(`Ready-to-Post Pack saved to ${packDir || "exports folder"} (caption copied)`);
    } catch (e) {
      toast.error(`Export Pack failed: ${e}`);
    } finally {
      setExportingPack(false);
    }
  };

  const handleSaveDraft = async () => {
    if (!clipId) return;
    try {
      const composition = JSON.stringify({
        format,
        verticalLayout,
        cropX,
        captionsOn,
        editedCaptions,
        trackSubject,
        voicePreset,
        captionStyle,
        transition,
        playbackSpeed,
        trimStartOffset,
        trimEndOffset,
        memeText,
        memeTextStartS,
        musicPath,
        musicVolume,
        autoDuckMusic,
        normalizeLufs,
        watermarkText,
        watermarkPos,
        discordFit,
        selectedPresetId,
        audioTracks: trackVolumesPayload(),
        moments,
        segments: compSegments,
      });
      await invoke("save_composition", { clipId, compositionJson: composition, recipeId: null });
      toast.success("Draft saved");
    } catch (e) {
      toast.error(`Save failed: ${e}`);
    }
  };

  const handleDiscard = () => navigate(-1);

  const reviewReturnUrl = `/review${reviewGame ? `?game=${encodeURIComponent(reviewGame)}` : ""}`;

  const advanceToNextReviewClip = async (finishedClipId: string) => {
    try {
      const pending = await invoke<Clip[]>("list_pending_review_clips", {
        gameId: reviewGame || null,
        limit: 10,
      });
      const next = (Array.isArray(pending) ? pending : []).find(c => c.id !== finishedClipId);
      if (next) {
        navigate(
          `/editor?clipId=${next.id}&fromReview=1${reviewGame ? `&reviewGame=${encodeURIComponent(reviewGame)}` : ""}`
        );
        return;
      }
    } catch {
      /* fallback to review queue */
    }
    toast.info("Review queue finished!");
    navigate(reviewReturnUrl);
  };

  const handleRenderApproveAndNext = async () => {
    if (!clip || reviewActionBusy) return;
    setReviewActionBusy(true);
    try {
      let editedClipPath = customPreviewPath;
      if (!editedClipPath) {
        setRenderingPreview(true);
        toast.info("Rendering edits before approving...");
        try {
          const { startMs, endMs } = effectiveTrimRangeMs();
          const result = await invoke<{ preview_path: string }>("render_clip_preview", {
            options: {
              video_path: clip.source_video,
              start_ms: startMs,
              end_ms: endMs,
              vertical_crop: format === "9:16",
              burn_captions: captionsOn,
              codec: "h264",
              quality: "original",
              ...buildStudioOptions(),
            },
          });
          if (result?.preview_path) {
            editedClipPath = result.preview_path;
            setCustomPreviewPath(result.preview_path);
            setViewMode("custom");
          }
        } finally {
          setRenderingPreview(false);
        }
      }
      if (!editedClipPath) {
        toast.error("Render produced no output path");
        return;
      }
      await invoke("save_clip_edited_path", {
        clipId: clip.id,
        editedClipPath,
      });
      await invoke("update_clip_status", { clipId: clip.id, newStatus: "approved" });
      await invoke("submit_clip_feedback", {
        feedbackJson: JSON.stringify({
          id: crypto.randomUUID(),
          clip_id: clip.id,
          action: "approve",
          rating: null,
          rationale_agreed: null,
          written_reason: null,
          feedback_at: new Date().toISOString(),
        }),
      });
      toast.success("Rendered, saved & approved — loading next clip");
      await advanceToNextReviewClip(clip.id);
    } catch (e) {
      toast.error(`Render & Approve failed: ${e}`);
    } finally {
      setReviewActionBusy(false);
    }
  };

  const handleReviewDecisionAndNext = async (decision: "approve" | "reject") => {
    if (!clip || reviewActionBusy) return;
    setReviewActionBusy(true);
    try {
      await invoke("update_clip_status", {
        clipId: clip.id,
        newStatus: decision === "reject" ? "rejected" : "approved",
      });
      await invoke("submit_clip_feedback", {
        feedbackJson: JSON.stringify({
          id: crypto.randomUUID(),
          clip_id: clip.id,
          action: decision,
          rating: null,
          rationale_agreed: null,
          written_reason: null,
          feedback_at: new Date().toISOString(),
        }),
      });
      toast.success(decision === "reject" ? "Clip rejected — loading next" : "Clip approved — loading next");
      await advanceToNextReviewClip(clip.id);
    } catch (e) {
      toast.error(`Review action failed: ${e}`);
    } finally {
      setReviewActionBusy(false);
    }
  };

  const handleVideoLoadedMetadata = () => {
    if (!clip || !videoRef.current) return;
    videoRef.current.playbackRate = playbackSpeed;
    if (!hasExtractedClip) {
      videoRef.current.currentTime = Math.max(0, clip.start_time_ms / 1000);
    } else if (trimStartOffset > 0 && viewMode === "original") {
      videoRef.current.currentTime = trimStartOffset;
    }
  };

  const handleVideoTimeUpdate = () => {
    const v = videoRef.current;
    if (!clip || !v) return;
    const t = hasExtractedClip ? v.currentTime : Math.max(0, v.currentTime - clip.start_time_ms / 1000);
    setCurrentTime(t);
    if (!hasExtractedClip) {
      const endSec = clip.end_time_ms / 1000;
      if (endSec > 0 && v.currentTime >= endSec) {
        v.pause();
        v.currentTime = Math.max(0, clip.start_time_ms / 1000);
      }
    } else if (viewMode === "original" && trimEndOffset > trimStartOffset && v.currentTime >= trimEndOffset) {
      v.pause();
      v.currentTime = trimStartOffset;
      syncTracksToVideo("pause");
    }
  };

  const togglePlay = () => {
    const v = videoRef.current;
    if (!v) return;
    if (v.paused) {
      if (viewMode === "original" && (v.currentTime < trimStartOffset || v.currentTime >= trimEndOffset)) {
        v.currentTime = trimStartOffset;
      }
      v.play().catch(() => {});
    } else {
      v.pause();
    }
  };

  const switchToIndividualStems = useCallback(() => {
    setAudioTracks(prev =>
      prev.map(t =>
        t.index === 0
          ? { ...t, muted: true, volume: 0 }
          : { ...t, muted: false, volume: t.volume > 0 ? t.volume : 1.0 }
      )
    );
    if (viewMode !== "original") setViewMode("original");
    toast.info("Individual Stems active — Main Mix muted so Game / Mic / Discord adjust independently.");
  }, [viewMode]);

  const switchToMainMixOnly = useCallback(() => {
    setAudioTracks(prev =>
      prev.map(t =>
        t.index === 0
          ? { ...t, muted: false, volume: t.volume > 0 ? t.volume : 1.0 }
          : { ...t, muted: true, volume: 0 }
      )
    );
    if (viewMode !== "original") setViewMode("original");
  }, [viewMode]);

  const updateTrack = (index: number, patch: Partial<AudioTrackItem>) => {
    // Live multi-track sliders only apply in Original playback mode — switch automatically so changes are audible immediately!
    if (audioTracks.length > 1 && viewMode !== "original") {
      setViewMode("original");
      toast.info("Switched to Original playback so you can hear your live multi-track mix.");
    }
    let switchedFromMainMix = false;
    setAudioTracks(prev => {
      const mainTrack = prev.find(t => t.index === 0);
      const mainIsActive = Boolean(mainTrack && !mainTrack.muted && mainTrack.volume > 0);
      const otherStemsWereDefaultOff = prev
        .filter(t => t.index > 0)
        .every(t => t.muted && t.volume === 0);

      // In OBS/Medal multi-track recordings, Track 1 (Main Mix) already contains Game + Mic + Discord baked together.
      // When the user adjusts any individual stem (Track 2/3/4), automatically mute Track 1 so Mic/Discord sliders actually take effect!
      if (index > 0 && mainIsActive) {
        switchedFromMainMix = true;
        return prev.map(t => {
          if (t.index === 0) {
            return { ...t, muted: true, volume: 0 };
          }
          if (t.index === index) {
            const nextVol = patch.volume !== undefined ? patch.volume : (t.volume > 0 ? t.volume : 1.0);
            const nextMuted = patch.muted !== undefined ? patch.muted : nextVol === 0;
            return { ...t, ...patch, volume: nextVol, muted: nextMuted };
          }
          if (otherStemsWereDefaultOff) {
            return { ...t, muted: false, volume: 1.0 };
          }
          return t;
        });
      }

      return prev.map(t => {
        if (t.index !== index) return t;
        // If unmuting a track that is currently at 0%, restore it to 100% so it's audible
        if (patch.muted === false && patch.volume === undefined && t.volume === 0) {
          return { ...t, ...patch, volume: 1.0 };
        }
        return { ...t, ...patch };
      });
    });
    if (switchedFromMainMix) {
      toast.info("Main Mix muted automatically so your Game / Mic / Discord sliders have independent control.");
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          {clip?.game_id && <Badge variant="outline" className="capitalize shrink-0">{clip.game_id}</Badge>}
          <h2 className="text-2xl font-bold tracking-tight truncate">
            {clip ? `Edit: ${clip.title ?? "Untitled Clip"}` : "Editor"}
          </h2>
        </div>
        <div className="flex gap-2 shrink-0">
          <Button variant="ghost" onClick={handleDiscard}>Back</Button>
          <Button variant="outline" onClick={handleSaveDraft}>Save Draft</Button>
          <Button onClick={handleExport} disabled={exporting || !clip}>
            {exporting ? "Exporting..." : "Export"}
          </Button>
        </div>
      </div>

      {fromReview && clip && (
        <div
          data-testid="editor-review-bar"
          className="flex items-center justify-between gap-3 flex-wrap rounded-lg border border-amber-500/35 bg-card/95 px-3.5 py-2.5 shadow-sm"
        >
          <div className="flex items-center gap-2 text-xs">
            <span className="inline-block h-2 w-2 rounded-full bg-amber-400" />
            <span className="font-semibold text-foreground">Editing from Review Queue</span>
            {reviewGame && (
              <Badge variant="secondary" className="text-[11px] capitalize">
                {reviewGame}
              </Badge>
            )}
          </div>
          <div className="flex items-center gap-2 flex-wrap">
            <Button
              data-testid="editor-render-approve-next"
              size="sm"
              className="h-8 text-xs bg-amber-500 hover:bg-amber-400 text-zinc-950 font-semibold"
              disabled={reviewActionBusy || renderingPreview}
              onClick={handleRenderApproveAndNext}
            >
              {reviewActionBusy && renderingPreview ? "Rendering..." : "Render, Approve & Next →"}
            </Button>
            <Button
              data-testid="editor-approve-next"
              size="sm"
              variant="default"
              className="h-8 text-xs"
              disabled={reviewActionBusy || renderingPreview}
              onClick={() => handleReviewDecisionAndNext("approve")}
            >
              Approve &amp; Next
            </Button>
            <Button
              size="sm"
              variant="outline"
              className="h-8 text-xs"
              disabled={reviewActionBusy || renderingPreview}
              onClick={() => handleReviewDecisionAndNext("reject")}
            >
              Reject &amp; Next
            </Button>
            <Button
              size="sm"
              variant="ghost"
              className="h-8 text-xs"
              disabled={reviewActionBusy}
              onClick={() => navigate(reviewReturnUrl)}
            >
              Back to Review
            </Button>
          </div>
        </div>
      )}

      {!clipId && (
        <Card className={BENTO_CARD}>
          <CardContent className="py-12 text-center text-muted-foreground">
            No clip selected. Go to the Clips tab and click a clip to open it here.
          </CardContent>
        </Card>
      )}

      {clipId && (
        <div className="grid grid-cols-[1fr_320px] gap-4">
          <div className="space-y-3">
            <div className="flex items-center justify-between gap-2 flex-wrap">
              <div className="flex gap-1.5">
                <Button variant={format === "16:9" ? "default" : "outline"} size="sm" onClick={() => setFormat("16:9")}>Landscape</Button>
                <Button variant={format === "9:16" ? "default" : "outline"} size="sm" onClick={() => setFormat("9:16")}>Vertical</Button>
              </div>
              <div className="flex gap-1.5 items-center">
                <Button variant={viewMode === "original" ? "default" : "outline"} size="sm" className="text-xs" onClick={() => setViewMode("original")}>Original</Button>
                {clip?.edited_clip_path ? (
                  <Button variant={viewMode === "ai" ? "default" : "outline"} size="sm" className="text-xs" onClick={() => setViewMode("ai")}>AI Edit</Button>
                ) : (
                  <Button variant="outline" size="sm" className="text-xs" disabled={generatingAiEdit} onClick={handleGenerateAiEdit}>
                    {generatingAiEdit ? "Rendering..." : "Generate AI Edit"}
                  </Button>
                )}
                {customPreviewPath && (
                  <Button variant={viewMode === "custom" ? "default" : "outline"} size="sm" className="text-xs" onClick={() => setViewMode("custom")}>Custom Preview</Button>
                )}
              </div>
            </div>

            <Card className={BENTO_CARD}>
              <CardContent className="pt-4 space-y-3">
                {videoSrc ? (
                  <div className="relative flex justify-center bg-black rounded-lg overflow-hidden">
                    <div
                      ref={overlayCanvasRef}
                      className="relative flex items-center justify-center"
                      style={{
                        maxHeight: format === "16:9" ? 320 : 400,
                        aspectRatio: format === "16:9" ? "16/9" : "9/16",
                        width: format === "9:16" ? 225 : "100%",
                      }}
                    >
                      <video
                        key={`${clip?.id ?? "v"}-${viewMode}-${videoSrc}`}
                        ref={videoRef}
                        src={videoSrc}
                        controls
                        muted={useLiveMultiTrackMixer}
                        onLoadedMetadata={handleVideoLoadedMetadata}
                        onTimeUpdate={handleVideoTimeUpdate}
                        onPlay={() => { setIsPlaying(true); syncTracksToVideo("play"); }}
                        onPause={() => { setIsPlaying(false); syncTracksToVideo("pause"); }}
                        onSeeked={() => syncTracksToVideo("seek")}
                        className="rounded-lg w-full h-full"
                        style={{
                          objectFit: format === "9:16" && verticalLayout !== "blur_canvas" ? "cover" : "contain",
                          objectPosition: `${Math.round(cropX * 100)}% 50%`,
                          background: "#000",
                        }}
                      />
                      {/* Interactive Overlay Positioning Layer (only in Original mode; baked into rendered previews) */}
                      {viewMode === "original" && visualOverlays.length > 0 && (
                        <div
                          data-testid="overlay-canvas"
                          className="pointer-events-none absolute inset-0 overflow-hidden"
                        >
                          {visualOverlays.map(ov => {
                            const isSelected = selectedOverlay?.id === ov.id;
                            const label = overlayDisplayLabel(ov);
                            return (
                              <div
                                key={ov.id}
                                data-testid={`draggable-overlay-${ov.id}`}
                                role="button"
                                tabIndex={0}
                                aria-label={`Drag overlay ${label}`}
                                title={`${label} (${Math.round(ov.x * 100)}%, ${Math.round(ov.y * 100)}%) — drag to position`}
                                onPointerDown={e => handleOverlayPointerDown(e, ov.id)}
                                onPointerMove={e => handleOverlayPointerMove(e, ov.id)}
                                onPointerUp={e => handleOverlayPointerUp(e, ov.id)}
                                onPointerCancel={e => handleOverlayPointerUp(e, ov.id)}
                                onClick={e => {
                                  e.stopPropagation();
                                  setSelectedOverlayId(ov.id);
                                }}
                                className={`pointer-events-auto absolute select-none touch-none cursor-grab active:cursor-grabbing rounded transition-shadow ${
                                  isSelected
                                    ? "border-2 border-primary ring-2 ring-primary/50 bg-black/25 shadow-lg"
                                    : "border-2 border-dashed border-yellow-400/80 bg-black/20 hover:border-primary"
                                }`}
                                style={{
                                  left: `${ov.x * 100}%`,
                                  top: `${ov.y * 100}%`,
                                  width: `${ov.scale * 100}%`,
                                  transform: "translate(-50%, -50%)",
                                }}
                              >
                                {ov.source.type === "gif" || ov.source.type === "sticker" ? (
                                  <img
                                    src={ov.source.url}
                                    alt={label}
                                    draggable={false}
                                    className="w-full h-auto max-h-36 object-contain pointer-events-none rounded"
                                  />
                                ) : ov.source.type === "image" ? (
                                  <img
                                    src={ov.source.path ? convertFileSrc(ov.source.path) : (ov.source.url ?? "")}
                                    alt={label}
                                    draggable={false}
                                    className="w-full h-auto max-h-36 object-contain pointer-events-none rounded"
                                  />
                                ) : ov.source.type === "text" ? (
                                  <div className="px-2 py-1 text-center font-black text-xs sm:text-sm tracking-wide uppercase text-yellow-300 drop-shadow">
                                    {ov.source.content}
                                  </div>
                                ) : ov.source.type === "vfx" ? (
                                  <div className="px-2.5 py-2 text-center rounded bg-gradient-to-br from-amber-500/35 via-orange-500/30 to-rose-500/35 border border-amber-400/70 shadow-[0_0_16px_rgba(251,146,60,0.45)]">
                                    <div className="text-xs sm:text-sm font-bold text-amber-100 drop-shadow whitespace-nowrap truncate">
                                      {VFX_ICON_MAP[ov.source.preset_id] ?? "✨"} {ov.source.label}
                                    </div>
                                    <div className="text-[9px] font-medium text-amber-200/90 uppercase tracking-wider mt-0.5">
                                      Video FX · {ov.duration_s.toFixed(2)}s
                                    </div>
                                  </div>
                                ) : ov.source.type === "local_vfx" ? (
                                  <div className="px-2.5 py-2 text-center rounded bg-gradient-to-br from-cyan-500/30 via-sky-500/25 to-indigo-500/30 border border-cyan-400/70 shadow-[0_0_16px_rgba(34,211,238,0.35)]">
                                    <div className="text-xs font-bold text-cyan-100 drop-shadow whitespace-nowrap truncate">
                                      🎞️ {ov.source.name}
                                    </div>
                                    <div className="text-[9px] font-medium text-cyan-200/90 uppercase tracking-wider mt-0.5">
                                      Local VFX · {ov.duration_s.toFixed(2)}s
                                    </div>
                                  </div>
                                ) : (
                                  <div className="px-2 py-1 text-center text-[11px] font-semibold text-white truncate">
                                    {label}
                                  </div>
                                )}
                                <span className="pointer-events-none absolute -top-4 left-0 rounded bg-black/80 px-1 py-0.5 text-[9px] font-mono text-white/90 whitespace-nowrap">
                                  {Math.round(ov.x * 100)}%,{Math.round(ov.y * 100)}%
                                  {ov.effect !== "none" ? ` · ${ov.effect}` : ""}
                                </span>
                              </div>
                            );
                          })}
                        </div>
                      )}
                      {viewMode !== "original" && visualOverlays.length > 0 && (
                        <button
                          type="button"
                          data-testid="rendered-overlay-lock-badge"
                          onClick={() => setViewMode("original")}
                          className="absolute top-2 right-2 z-10 rounded-full bg-black/80 hover:bg-black text-white/95 border border-white/20 px-2.5 py-1 text-[11px] font-medium shadow-md backdrop-blur-sm transition-colors cursor-pointer"
                        >
                          Overlays baked in · Edit Overlays
                        </button>
                      )}
                      {stickersEnabled && memeText.trim() && viewMode === "original" && (
                        <div className="pointer-events-none absolute top-4 left-1/2 -translate-x-1/2 px-3 py-1 rounded bg-black/75 border border-yellow-400/70 text-yellow-300 font-black text-sm tracking-wider uppercase shadow-lg">
                          {memeText}
                        </div>
                      )}
                      {viewMode === "original" && activeCaption.text && (
                        <div
                          data-testid="live-caption-overlay"
                          className="pointer-events-none absolute bottom-12 left-1/2 -translate-x-1/2 px-3 py-1 text-center max-w-[90%]"
                          style={
                            captionStyle === "bar"
                              ? { background: "rgba(0,0,0,0.75)", color: activeCaption.color || "#fff", fontSize: 16, fontWeight: 700, borderRadius: 4 }
                              : captionStyle === "karaoke"
                              ? { color: activeCaption.color || "#fde047", fontSize: 20, fontWeight: 800, textShadow: "0 2px 6px #000" }
                              : captionStyle === "hormozi"
                              ? { color: activeCaption.color || "#facc15", fontSize: 26, fontWeight: 900, textShadow: "0 3px 8px #000", letterSpacing: "0.04em" }
                              : { color: activeCaption.color || "#ffffff", fontSize: 19, fontWeight: 800, textShadow: "0 2px 6px #000" }
                          }
                        >
                          {activeCaption.text}
                        </div>
                      )}
                    </div>
                  </div>
                ) : (
                  <div className="aspect-video bg-muted rounded-lg flex items-center justify-center">
                    <span className="text-muted-foreground text-sm">No video loaded</span>
                  </div>
                )}

                {/* Real-Time Playback Controls */}
                <div className="flex items-center justify-between gap-3 flex-wrap text-xs">
                  <div className="flex items-center gap-2">
                    <Button size="sm" variant="outline" className="h-7 text-xs" onClick={togglePlay}>
                      {isPlaying ? "Pause" : "Play"}
                    </Button>
                    <span className="text-muted-foreground tabular-nums">
                      {currentTime.toFixed(1)}s / {clipDurationSec.toFixed(1)}s
                    </span>
                    {format === "9:16" && (
                      <Badge variant="secondary" className="text-[10px]">
                        {VERTICAL_LAYOUTS.find(l => l.id === verticalLayout)?.name}
                      </Badge>
                    )}
                  </div>
                  <div className="flex items-center gap-1.5">
                    <span className="text-muted-foreground">Speed:</span>
                    {SPEEDS.map(sp => (
                      <Button
                        key={sp}
                        size="sm"
                        variant={playbackSpeed === sp ? "default" : "ghost"}
                        className="h-6 px-1.5 text-[11px]"
                        onClick={() => setPlaybackSpeed(sp)}
                      >
                        {sp}x
                      </Button>
                    ))}
                  </div>
                </div>

                {format === "9:16" && verticalLayout !== "blur_canvas" && (
                  <div className="flex items-center gap-2 text-xs">
                    <span className="text-muted-foreground w-24">Crop Pan:</span>
                    <input
                      type="range"
                      min={0}
                      max={100}
                      value={Math.round(cropX * 100)}
                      onChange={e => setCropX(Number(e.target.value) / 100)}
                      className="flex-1"
                    />
                    <span className="w-10 text-right tabular-nums">{Math.round(cropX * 100)}%</span>
                  </div>
                )}
              </CardContent>
            </Card>

            {/* Live Effect Toggle Chip Strip */}
            <div
              data-testid="editor-fx-toggle-strip"
              className="flex items-center gap-1.5 flex-wrap rounded-xl border border-border/70 bg-card/85 px-3 py-2 shadow-sm"
            >
              <span className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground mr-1">
                Live FX
              </span>
              {[
                { key: "captions", label: "Captions", active: captionsOn, toggle: () => setCaptionsOn((v) => !v) },
                { key: "vfx", label: "Video FX", active: vfxEnabled, toggle: () => setVfxEnabled((v) => !v) },
                { key: "shake", label: "Camera Shake", active: cameraShake, toggle: () => setCameraShake((v) => !v) },
                { key: "sfx", label: "Studio SFX", active: sfxEnabled, toggle: () => setSfxEnabled((v) => !v) },
                { key: "music", label: "Music", active: musicEnabled, toggle: () => setMusicEnabled((v) => !v) },
                { key: "stickers", label: "GIFs/Stickers", active: stickersEnabled, toggle: () => setStickersEnabled((v) => !v) },
                { key: "watermark", label: "Watermark", active: watermarkEnabled, toggle: () => setWatermarkEnabled((v) => !v) },
              ].map((chip) => (
                <button
                  key={chip.key}
                  type="button"
                  data-testid={`fx-chip-${chip.key}`}
                  aria-pressed={chip.active}
                  onClick={chip.toggle}
                  className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-medium transition-colors cursor-pointer ${
                    chip.active
                      ? "border-primary/60 bg-primary/15 text-foreground"
                      : "border-border/60 bg-muted/30 text-muted-foreground hover:bg-muted/60"
                  }`}
                >
                  <span
                    className={`h-1.5 w-1.5 rounded-full ${
                      chip.active ? "bg-primary" : "bg-muted-foreground/40"
                    }`}
                  />
                  <span>{chip.label}</span>
                </button>
              ))}
            </div>

            {/* Real-Time Multi-Track Audio Mixer */}
            <Card className={BENTO_CARD}>
              <CardHeader className="py-2 flex flex-row items-center justify-between gap-2 flex-wrap">
                <CardTitle className="text-sm">
                  Audio Track Mixer {audioTracks.length > 1 ? `(${audioTracks.length} tracks detected)` : ""}
                </CardTitle>
                <div className="flex items-center gap-1.5 flex-wrap">
                  {audioTracks.length > 1 && (
                    <>
                      <Button
                        type="button"
                        size="sm"
                        variant={audioTracks[0]?.muted ? "default" : "outline"}
                        className="h-6 px-2 text-[10.5px]"
                        onClick={switchToIndividualStems}
                      >
                        Individual Stems
                      </Button>
                      <Button
                        type="button"
                        size="sm"
                        variant={!audioTracks[0]?.muted ? "default" : "outline"}
                        className="h-6 px-2 text-[10.5px]"
                        onClick={switchToMainMixOnly}
                      >
                        Main Mix Only
                      </Button>
                    </>
                  )}
                  {useLiveMultiTrackMixer ? (
                    <Badge variant="outline" className="text-[11px] text-green-400 border-green-500/40">
                      Live Multi-Track Sync
                    </Badge>
                  ) : audioTracks.length > 1 ? (
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      className="h-6 px-2 text-[10.5px] text-amber-400"
                      onClick={() => setViewMode("original")}
                    >
                      Switch to Original for Live Mix
                    </Button>
                  ) : null}
                </div>
              </CardHeader>
              <CardContent className="space-y-2">
                {loadingTracks && <p className="text-xs text-muted-foreground">Scanning audio tracks from source recording...</p>}
                {!loadingTracks && audioTracks.length === 0 && (
                  <p className="text-xs text-muted-foreground">Single audio stream active.</p>
                )}
                {audioTracks.map(tr => (
                  <div key={tr.index} className="flex items-center gap-2 text-xs bg-muted/40 rounded px-2.5 py-1.5">
                    <Button
                      size="sm"
                      variant={tr.muted ? "destructive" : "outline"}
                      className="h-6 px-2 text-[11px] shrink-0"
                      onClick={() => updateTrack(tr.index, { muted: !tr.muted })}
                    >
                      {tr.muted ? "Muted" : "On"}
                    </Button>
                    <div className="w-36 shrink-0 truncate" title={`${tr.label} (${tr.mean_db} dB)`}>
                      <span className="font-medium">{tr.label}</span>
                      <span className="text-muted-foreground ml-1">({tr.mean_db} dB)</span>
                    </div>
                    <input
                      type="range"
                      aria-label={`${tr.label} volume`}
                      min={0}
                      max={300}
                      step={5}
                      value={Math.round(tr.volume * 100)}
                      onChange={e => {
                        const vol = Number(e.target.value) / 100;
                        updateTrack(tr.index, { volume: vol, muted: vol === 0 });
                      }}
                      className="flex-1"
                    />
                    <span className="w-11 text-right tabular-nums">{Math.round(tr.volume * 100)}%</span>
                  </div>
                ))}
              </CardContent>
            </Card>

            {/* Timeline with Multi-Color Semantic Key Moments & Trim Handles */}
            <Card className={BENTO_CARD}>
              <CardHeader className="py-2 flex flex-row items-center justify-between">
                <CardTitle className="text-sm">Timeline</CardTitle>
                {isTrimmed && (
                  <Button
                    variant="ghost"
                    size="sm"
                    className="h-6 px-2 text-[11px]"
                    onClick={() => {
                      setTrimStartOffset(0);
                      setTrimEndOffset(Math.round(clipDurationSec * 10) / 10);
                    }}
                  >
                    Reset Trim
                  </Button>
                )}
              </CardHeader>
              <CardContent>
                <div className="space-y-2">
                  {clip && (
                    <div className="flex justify-between text-xs text-muted-foreground">
                      <span>{(clip.start_time_ms / 1000).toFixed(1)}s</span>
                      <span>
                        Kept: {Math.max(0.5, (trimEndOffset > trimStartOffset ? trimEndOffset : clipDurationSec) - trimStartOffset).toFixed(1)}s / {clipDurationSec.toFixed(1)}s
                      </span>
                      <span>{(clip.end_time_ms / 1000).toFixed(1)}s</span>
                    </div>
                  )}
                  <div className="relative h-8 bg-muted rounded overflow-hidden">
                    {/* Active kept trim window */}
                    <div
                      className="absolute inset-y-0 bg-primary/15 border-x-2 border-primary/70 pointer-events-none"
                      style={{
                        left: `${Math.min(100, Math.max(0, (trimStartOffset / clipDurationSec) * 100))}%`,
                        right: `${Math.min(100, Math.max(0, 100 - ((trimEndOffset > trimStartOffset ? trimEndOffset : clipDurationSec) / clipDurationSec) * 100))}%`,
                      }}
                    />
                    {moments.map((m, i) => {
                      const clipDur = clip ? Math.max(1, clip.end_time_ms - clip.start_time_ms) : 1;
                      const pos = clip ? ((m.timestamp_ms - clip.start_time_ms) / clipDur) * 100 : 0;
                      return (
                        <div
                          key={i}
                          className={`absolute top-2.5 w-2.5 h-2.5 rounded-full ${markerColor(m.type)} cursor-pointer ring-1 ring-black/40`}
                          style={{ left: `${Math.max(0, Math.min(97, pos))}%` }}
                          title={`${m.type}: ${m.label || m.type} @ ${(m.timestamp_ms / 1000).toFixed(1)}s`}
                          onClick={() => {
                            if (videoRef.current && clip) {
                              videoRef.current.currentTime = hasExtractedClip
                                ? Math.max(0, (m.timestamp_ms - clip.start_time_ms) / 1000)
                                : m.timestamp_ms / 1000;
                            }
                          }}
                        />
                      );
                    })}
                  </div>

                  {/* Start/End Trim Controls */}
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-1 text-xs">
                    <div className="flex items-center gap-2">
                      <span className="text-muted-foreground shrink-0">Trim Start</span>
                      <input
                        type="range"
                        min={0}
                        max={Math.max(0.5, clipDurationSec - 1)}
                        step={0.5}
                        value={trimStartOffset}
                        onChange={e => {
                          const val = Number(e.target.value);
                          setTrimStartOffset(Math.min(val, Math.max(0, trimEndOffset - 1)));
                        }}
                        className="flex-1"
                      />
                      <input
                        type="number"
                        aria-label="Trim Start (s)"
                        min={0}
                        max={Math.max(0, trimEndOffset - 0.5)}
                        step={0.5}
                        value={trimStartOffset}
                        onChange={e => {
                          const val = Math.max(0, Number(e.target.value) || 0);
                          setTrimStartOffset(Math.min(val, Math.max(0, trimEndOffset - 0.5)));
                        }}
                        className="w-16 text-xs bg-muted border border-border rounded px-1.5 py-0.5 text-right tabular-nums"
                      />
                    </div>
                    <div className="flex items-center gap-2">
                      <span className="text-muted-foreground shrink-0">Trim End</span>
                      <input
                        type="range"
                        min={1}
                        max={clipDurationSec}
                        step={0.5}
                        value={trimEndOffset}
                        onChange={e => {
                          const val = Number(e.target.value);
                          setTrimEndOffset(Math.max(val, trimStartOffset + 1));
                        }}
                        className="flex-1"
                      />
                      <input
                        type="number"
                        aria-label="Trim End (s)"
                        min={Math.min(clipDurationSec, trimStartOffset + 0.5)}
                        max={clipDurationSec}
                        step={0.5}
                        value={trimEndOffset}
                        onChange={e => {
                          const val = Math.min(clipDurationSec, Number(e.target.value) || clipDurationSec);
                          setTrimEndOffset(Math.max(val, trimStartOffset + 0.5));
                        }}
                        className="w-16 text-xs bg-muted border border-border rounded px-1.5 py-0.5 text-right tabular-nums"
                      />
                    </div>
                  </div>

                  {moments.length === 0 ? (
                    <p className="text-xs text-muted-foreground">No key moments detected for this clip.</p>
                  ) : (
                    <p className="text-xs text-muted-foreground">
                      {moments.length} key moments (green=play/kill, red=death/fail, yellow=reaction, orange=audio peak, purple=motion, blue=scene)
                    </p>
                  )}
                </div>
              </CardContent>
            </Card>
          </div>

          {/* Right Sidebar: Independently Collapsible Noir Bento Accordion Drawers */}
          <div className="space-y-2.5">
            {/* 1. Format & Trim */}
            <EditorDrawer
              id="editor-drawer-format"
              title="Format & Trim"
              open={openDrawers.format}
              onToggle={() => toggleDrawer("format")}
              badge={format}
            >
              <div>
                <label className="text-xs font-medium">9:16 Vertical Layout</label>
                <select
                  aria-label="Vertical Layout"
                  className="w-full mt-1 text-xs bg-muted border border-border rounded px-2 py-1.5"
                  value={verticalLayout}
                  onChange={e => {
                    const next = e.target.value;
                    if (isVerticalLayout(next)) {
                      setVerticalLayout(next);
                      if (next !== "center") setFormat("9:16");
                    }
                  }}
                >
                  {VERTICAL_LAYOUTS.map(l => (
                    <option key={l.id} value={l.id}>{l.name}</option>
                  ))}
                </select>
              </div>

              <div>
                <label className="text-xs font-medium">Transitions</label>
                <select
                  aria-label="Transitions"
                  className="w-full mt-1 text-xs bg-muted border border-border rounded px-2 py-1.5"
                  value={transition}
                  onChange={e => setTransition(e.target.value)}
                >
                  {TRANSITIONS.map(t => <option key={t.id} value={t.id}>{t.name}</option>)}
                </select>
              </div>

              <div className="flex items-center justify-between">
                <span className="text-xs">Track subject (9:16)</span>
                <Switch checked={trackSubject} onCheckedChange={(v) => { setTrackSubject(v); if (v) setFormat("9:16"); }} />
              </div>
            </EditorDrawer>

            {/* 2. Video FX & Camera Rig (open by default) */}
            <EditorDrawer
              id="editor-drawer-vfx"
              title="Video FX & Camera Rig"
              open={openDrawers.vfx}
              onToggle={() => toggleDrawer("vfx")}
              badge={compSegments.filter(s => s.source.type === "vfx" || s.source.type === "local_vfx").length}
              masterToggle={{
                checked: vfxEnabled,
                onCheckedChange: setVfxEnabled,
                ariaLabel: "Toggle Video FX",
              }}
            >
              <div className="flex items-center justify-between gap-2 rounded-md bg-muted/40 border border-border/60 px-2.5 py-1.5">
                <div>
                  <span className="text-xs font-medium block">Camera Impact Shake</span>
                  <span className="text-[10px] text-muted-foreground">Micro-shake on impact VFX hits</span>
                </div>
                <Switch
                  data-testid="camera-shake-toggle"
                  aria-label="Camera Impact Shake"
                  checked={cameraShake}
                  onCheckedChange={setCameraShake}
                />
              </div>

              {/* Built-in Video FX (1-click animated visual overlays) */}
              <div
                data-testid="builtin-vfx-panel"
                className="space-y-1.5 rounded-md bg-muted/40 border border-border/60 p-2"
              >
                <div className="flex items-center justify-between">
                  <span className="text-xs font-medium">Built-in Video FX</span>
                  <span className="text-[10px] text-muted-foreground">1-click VFX</span>
                </div>
                <div className="grid grid-cols-2 gap-1.5">
                  {vfxPresets.map(preset => (
                    <Button
                      key={preset.id}
                      type="button"
                      variant="outline"
                      size="sm"
                      data-testid={`add-vfx-${preset.id}`}
                      title={preset.description ?? `Add ${preset.label} visual effect`}
                      className="h-7 px-2 text-[11px] justify-start gap-1 border-amber-500/30 hover:border-amber-400/70 hover:bg-amber-500/10"
                      onClick={() => {
                        if (!vfxEnabled) setVfxEnabled(true);
                        addToComposition({
                          type: "vfx",
                          preset_id: preset.id,
                          label: preset.label,
                        });
                        toast.success(`Added ${preset.label} VFX`);
                      }}
                    >
                      <span>{VFX_ICON_MAP[preset.id] ?? "✨"}</span>
                      <span className="truncate">{preset.label}</span>
                    </Button>
                  ))}
                </div>
              </div>

              {/* Local Stock VFX (drop-in alpha/screen overlays) */}
              <div
                data-testid="local-vfx-panel"
                className="space-y-1.5 rounded-md bg-muted/40 border border-border/60 p-2"
              >
                <div className="flex items-center justify-between gap-1">
                  <span className="text-xs font-medium">
                    Local Stock VFX ({(nativeAssets?.local_vfx ?? []).length})
                  </span>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="h-5 px-1.5 text-[10px] gap-1"
                    onClick={() => {
                      const targetDir = nativeAssets?.vfx_dir;
                      if (targetDir) {
                        invoke("shell_open", { path: targetDir }).catch(() => {
                          toast.info("Drop VFX files into %APPDATA%\\com.gamepilot.app\\vfx\\");
                        });
                      } else {
                        toast.info("Drop VFX files into %APPDATA%\\com.gamepilot.app\\vfx\\");
                      }
                    }}
                  >
                    <FolderOpen className="h-3 w-3" />
                    <span>Open VFX Folder</span>
                  </Button>
                </div>
                {(nativeAssets?.local_vfx ?? []).length === 0 ? (
                  <p className="text-[11px] text-muted-foreground">
                    Drop transparent WebM/MOV/MP4 stock VFX into <span className="font-mono text-[10px]">%APPDATA%\com.gamepilot.app\vfx\</span>.
                  </p>
                ) : (
                  <div className="space-y-1 max-h-28 overflow-y-auto">
                    {(nativeAssets?.local_vfx ?? []).map(vfxFile => (
                      <div
                        key={vfxFile.path}
                        className="flex items-center justify-between bg-background/60 border border-border/50 rounded px-2 py-1 text-[11px]"
                      >
                        <span className="truncate">{vfxFile.name}</span>
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          className="h-5 px-1.5 text-[10px] shrink-0"
                          onClick={() => {
                            if (!vfxEnabled) setVfxEnabled(true);
                            addToComposition({
                              type: "local_vfx",
                              path: vfxFile.path,
                              name: vfxFile.name,
                            });
                            toast.success(`Added local VFX "${vfxFile.name}"`);
                          }}
                        >
                          Add
                        </Button>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </EditorDrawer>

            {/* 3. Captions & Voice */}
            <EditorDrawer
              id="editor-drawer-captions"
              title="Captions & Voice"
              open={openDrawers.captions}
              onToggle={() => toggleDrawer("captions")}
              badge={editedCaptions.length}
              masterToggle={{
                checked: captionsOn,
                onCheckedChange: setCaptionsOn,
                ariaLabel: "Toggle Captions",
              }}
            >
              <div>
                <label className="text-xs font-medium">Voice Mod</label>
                <select
                  aria-label="Voice Mod"
                  className="w-full mt-1 text-xs bg-muted border border-border rounded px-2 py-1.5"
                  value={voicePreset}
                  onChange={e => setVoicePreset(e.target.value)}
                >
                  {VOICE_PRESETS.map(v => <option key={v.id} value={v.id}>{v.name}</option>)}
                </select>
                {voicePreset !== "none" && (
                  <Button
                    variant="outline"
                    size="sm"
                    className="text-xs mt-1.5 w-full"
                    disabled={renderingPreview}
                    onClick={() => handleRenderPreview(voicePreset)}
                  >
                    {renderingPreview ? "Rendering..." : "Preview Voice Mod"}
                  </Button>
                )}
              </div>

              <div className="space-y-1.5">
                <label className="text-xs font-medium">Captions</label>
                <div className="flex items-center justify-between mt-1">
                  <span className="text-xs text-muted-foreground">Burn-in captions</span>
                  <Switch checked={captionsOn} onCheckedChange={setCaptionsOn} />
                </div>
                {captionsOn && (
                  <>
                    <select
                      aria-label="Caption Style"
                      className="w-full mt-1 text-xs bg-muted border border-border rounded px-2 py-1.5"
                      value={captionStyle}
                      onChange={e => setCaptionStyle(e.target.value)}
                    >
                      {CAPTION_STYLES.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
                    </select>

                    {/* Click-to-Fix Inline Captions Editor */}
                    <div className="rounded-md bg-muted/40 border border-border/60 p-2 space-y-1.5">
                      <div className="flex items-center justify-between">
                        <span className="text-[11px] font-medium">
                          Click-to-Fix Captions ({editedCaptions.length})
                        </span>
                        <div className="flex gap-1">
                          {captionsModified && (
                            <Button variant="ghost" size="sm" className="h-5 px-1.5 text-[10px]" onClick={resetCaptions}>
                              Reset
                            </Button>
                          )}
                          <Button variant="ghost" size="sm" className="h-5 px-1.5 text-[10px]" onClick={addManualCaption}>
                            + Line
                          </Button>
                        </div>
                      </div>
                      {editedCaptions.length === 0 ? (
                        <p className="text-[11px] text-muted-foreground">
                          No Whisper transcript segments detected. Click &quot;+ Line&quot; to add manual captions.
                        </p>
                      ) : (
                        <div className="space-y-1 max-h-40 overflow-y-auto pr-0.5">
                          {editedCaptions.map((seg, idx) => {
                            const relStart = clip ? Math.max(0, seg.start - clip.start_time_ms / 1000) : seg.start;
                            const activeSpeakerId = seg.speaker_id || speakerProfiles[0]?.speaker_id || "speaker_0";
                            const activeProfile =
                              speakerProfiles.find(p => p.speaker_id === activeSpeakerId) ?? speakerProfiles[0];
                            const speakerColor = activeProfile?.color ?? "#22d3ee";
                            return (
                              <div key={`${idx}-${seg.start}`} className="flex items-center gap-1">
                                <button
                                  type="button"
                                  className="text-[10px] font-mono text-muted-foreground hover:text-foreground shrink-0 px-1 py-0.5 rounded bg-background/70 border border-border/50"
                                  title="Seek video to caption"
                                  onClick={() => {
                                    if (videoRef.current) {
                                      videoRef.current.currentTime = hasExtractedClip ? relStart : seg.start;
                                    }
                                  }}
                                >
                                  {relStart.toFixed(1)}s
                                </button>
                                <select
                                  aria-label={`Caption speaker ${idx + 1}`}
                                  title={`Speaker: ${activeProfile?.name ?? activeSpeakerId}`}
                                  className="h-5 max-w-[78px] shrink-0 text-[10px] font-medium rounded-full px-1.5 bg-background border cursor-pointer"
                                  style={{
                                    borderColor: speakerColor,
                                    color: speakerColor,
                                  }}
                                  value={activeSpeakerId}
                                  onChange={e => updateCaptionSpeaker(idx, e.target.value)}
                                >
                                  {speakerProfiles.map(sp => (
                                    <option
                                      key={sp.speaker_id}
                                      value={sp.speaker_id}
                                      style={{ color: sp.color, backgroundColor: "#0f172a" }}
                                    >
                                      ● {sp.name}
                                    </option>
                                  ))}
                                </select>
                                <input
                                  type="text"
                                  aria-label={`Caption segment ${idx + 1}`}
                                  className="flex-1 min-w-0 text-[11px] bg-background border border-border rounded px-1.5 py-0.5"
                                  value={seg.text}
                                  onChange={e => updateCaptionText(idx, e.target.value)}
                                />
                              </div>
                            );
                          })}
                        </div>
                      )}
                      {editedCaptions.length > 0 && (
                        <Button
                          variant="outline"
                          size="sm"
                          className="w-full h-6 text-[11px]"
                          disabled={renderingPreview || !clip}
                          onClick={() => handleRenderPreview()}
                        >
                          {renderingPreview ? "Re-rendering..." : "Re-render Captions"}
                        </Button>
                      )}
                    </div>
                  </>
                )}
              </div>
            </EditorDrawer>

            {/* 4. Audio & Studio SFX */}
            <EditorDrawer
              id="editor-drawer-audio"
              title="Audio & Studio SFX"
              open={openDrawers.audio}
              onToggle={() => toggleDrawer("audio")}
              badge={compSegments.filter(s => s.source.type === "sfx" || s.source.type === "audio").length}
              masterToggle={{
                checked: sfxEnabled,
                onCheckedChange: setSfxEnabled,
                ariaLabel: "Toggle Studio SFX",
              }}
            >
              <AudioBrowser
                onAdd={addToComposition}
                localSfx={nativeAssets?.local_sfx ?? []}
                sfxDir={nativeAssets?.sfx_dir ?? ""}
              />

              <Separator />

              {/* Background Music Auto-Ducking & -14 LUFS Mastering */}
              <div className="space-y-2 rounded-md bg-muted/40 border border-border/60 p-2.5">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-medium">Background Music &amp; Mastering</span>
                  {nativeAssets?.music_dir && (
                    <Button
                      variant="ghost"
                      size="sm"
                      className="h-5 px-1.5 text-[10px]"
                      onClick={() => invoke("shell_open", { path: nativeAssets.music_dir }).catch(() => {})}
                    >
                      Music Folder
                    </Button>
                  )}
                </div>

                <div className="space-y-1.5">
                  <select
                    aria-label="Background Music Track"
                    className="w-full text-xs bg-background border border-border rounded px-2 py-1"
                    value={musicPath}
                    onChange={e => setMusicPath(e.target.value)}
                  >
                    <option value="">No background music</option>
                    {(nativeAssets?.local_music ?? []).map(m => (
                      <option key={m.path} value={m.path}>{m.name}</option>
                    ))}
                    {musicPath && !(nativeAssets?.local_music ?? []).some(m => m.path === musicPath) && (
                      <option value={musicPath}>{musicPath.split(/[/\\]/).pop() || "Custom Music"}</option>
                    )}
                  </select>
                  <div className="flex gap-1">
                    <Button variant="outline" size="sm" className="flex-1 text-xs h-7" onClick={pickBackgroundMusic}>
                      Browse Music...
                    </Button>
                    {musicPath && (
                      <Button variant="ghost" size="sm" className="text-xs h-7 px-2" onClick={() => setMusicPath("")}>
                        Clear
                      </Button>
                    )}
                  </div>
                </div>

                <div className="space-y-1">
                  <div className="flex items-center justify-between text-[11px]">
                    <span className="text-muted-foreground">Music Volume</span>
                    <span className="tabular-nums">{Math.round(musicVolume * 100)}%</span>
                  </div>
                  <input
                    type="range"
                    aria-label="Music Level (%)"
                    min={0}
                    max={100}
                    step={5}
                    value={Math.round(musicVolume * 100)}
                    onChange={e => setMusicVolume(Number(e.target.value) / 100)}
                    className="w-full"
                  />
                </div>

                <div className="flex items-center justify-between gap-2 pt-0.5">
                  <span className="text-[11px] text-muted-foreground">Auto-Duck Music (-12 dB on speech)</span>
                  <Switch
                    aria-label="Auto-Duck Music"
                    checked={autoDuckMusic}
                    onCheckedChange={setAutoDuckMusic}
                  />
                </div>
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[11px] text-muted-foreground">Normalize to -14 LUFS</span>
                  <Switch
                    aria-label="Normalize -14 LUFS"
                    checked={normalizeLufs}
                    onCheckedChange={setNormalizeLufs}
                  />
                </div>
              </div>
            </EditorDrawer>

            {/* 5. Stickers & GIFs */}
            <EditorDrawer
              id="editor-drawer-stickers"
              title="Stickers & GIFs"
              open={openDrawers.stickers}
              onToggle={() => toggleDrawer("stickers")}
              badge={compSegments.filter(s => s.source.type === "gif" || s.source.type === "sticker" || s.source.type === "image" || s.source.type === "text").length}
              masterToggle={{
                checked: stickersEnabled,
                onCheckedChange: setStickersEnabled,
                ariaLabel: "Toggle Stickers and GIFs",
              }}
            >
              <GiphyBrowser
                onAdd={addToComposition}
                nativeAssets={nativeAssets}
                memeText={memeText}
                memeTextStartS={memeTextStartS}
                onMemeTextChange={setMemeText}
                onMemeTextStartChange={setMemeTextStartS}
              />
            </EditorDrawer>

            {/* 6. Brand & Export */}
            <EditorDrawer
              id="editor-drawer-export"
              title="Brand & Export"
              open={openDrawers.export}
              onToggle={() => toggleDrawer("export")}
              badge={exportCodec.toUpperCase()}
              masterToggle={{
                checked: watermarkEnabled,
                onCheckedChange: setWatermarkEnabled,
                ariaLabel: "Toggle Watermark",
              }}
            >
              {/* AI Viral Thumbnail Studio */}
              <div className="space-y-2 rounded-md bg-muted/40 border border-border/60 p-2.5">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-medium">Viral Thumbnail Studio</span>
                  <Badge variant="secondary" className="text-[10px]">1280×720</Badge>
                </div>
                <input
                  type="text"
                  aria-label="Thumbnail Hook"
                  className="w-full text-xs bg-background border border-border rounded px-2 py-1"
                  placeholder="Optional hook text (e.g. 1v5 CLUTCH!)"
                  value={thumbnailHook}
                  onChange={e => setThumbnailHook(e.target.value)}
                />
                <Button
                  size="sm"
                  variant="secondary"
                  className="w-full text-xs"
                  disabled={generatingThumbnails || !clip}
                  onClick={handleGenerateThumbnails}
                >
                  {generatingThumbnails ? "Generating Thumbnails..." : "Generate AI Thumbnails"}
                </Button>
                {thumbnailVariants.length > 0 && (
                  <div className="grid grid-cols-1 gap-2 pt-1">
                    {thumbnailVariants.map(variant => {
                      const isActive = activeThumbnailPath === variant.path;
                      return (
                        <button
                          key={`${variant.style}-${variant.path}`}
                          type="button"
                          onClick={() => handleSelectThumbnail(variant)}
                          className={`text-left rounded-md overflow-hidden border transition-all ${
                            isActive
                              ? "border-primary ring-2 ring-primary/60 bg-primary/10"
                              : "border-border hover:border-primary/60 bg-background/60"
                          }`}
                        >
                          <div className="aspect-video bg-black overflow-hidden">
                            <img
                              src={convertFileSrc(variant.path)}
                              alt={variant.label}
                              className="w-full h-full object-cover"
                            />
                          </div>
                          <div className="flex items-center justify-between px-2 py-1 text-[11px]">
                            <span className="font-medium truncate">{variant.label}</span>
                            {isActive ? (
                              <Badge variant="default" className="text-[9px] h-4 px-1.5">Active Cover</Badge>
                            ) : (
                              <span className="text-[10px] text-muted-foreground">Use Cover</span>
                            )}
                          </div>
                        </button>
                      );
                    })}
                  </div>
                )}
              </div>

              <Separator />

              {/* Creator Brand Kit Preset */}
              <div>
                <label className="text-xs font-medium">Apply Brand Preset</label>
                <select
                  aria-label="Brand Preset"
                  className="w-full mt-1 text-xs bg-muted border border-border rounded px-2 py-1.5"
                  value={selectedPresetId}
                  onChange={e => applyBrandPreset(e.target.value)}
                >
                  <option value="">Custom Settings</option>
                  {brandPresets.map(p => (
                    <option key={p.id} value={p.id}>{p.name}</option>
                  ))}
                </select>
              </div>

              {/* Watermark Text & Position */}
              <div className="space-y-1.5">
                <label className="text-xs font-medium">Creator Watermark</label>
                <input
                  type="text"
                  aria-label="Watermark Text"
                  className="w-full text-xs bg-muted border border-border rounded px-2 py-1.5"
                  placeholder="@YourHandle"
                  value={watermarkText}
                  onChange={e => setWatermarkText(e.target.value)}
                />
                <select
                  aria-label="Watermark Position"
                  className="w-full text-xs bg-muted border border-border rounded px-2 py-1"
                  value={watermarkPos}
                  onChange={e => setWatermarkPos(e.target.value)}
                >
                  {WATERMARK_POSITIONS.map(pos => (
                    <option key={pos.id} value={pos.id}>{pos.name}</option>
                  ))}
                </select>
              </div>

              {/* Discord Auto-Fit Toggle */}
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs text-muted-foreground">Fit for Discord (&lt; 9.5 MB)</span>
                <Switch
                  aria-label="Discord Auto-Fit"
                  checked={discordFit}
                  onCheckedChange={setDiscordFit}
                />
              </div>

              <Separator />

              <div>
                <label className="text-xs font-medium">Format</label>
                <select
                  aria-label="Export Format"
                  className="w-full mt-1 text-xs bg-muted border border-border rounded px-2 py-1.5"
                  value={exportCodec}
                  onChange={e => setExportCodec(e.target.value as "h264" | "hevc")}
                >
                  <option value="h264">MP4 (H.264)</option>
                  <option value="hevc">MP4 (HEVC)</option>
                </select>
              </div>
              <div>
                <label className="text-xs font-medium">Quality</label>
                <select
                  aria-label="Export Quality"
                  className="w-full mt-1 text-xs bg-muted border border-border rounded px-2 py-1.5"
                  value={exportQuality}
                  onChange={e => setExportQuality(e.target.value as "original" | "1080p" | "4k")}
                >
                  <option value="original">Original Resolution (High)</option>
                  <option value="1080p">High (1080p)</option>
                  <option value="4k">Ultra (4K)</option>
                </select>
              </div>
              <Separator />
              <div className="text-xs font-medium">Quick Export</div>
              <div className="flex flex-wrap gap-1">
                {["TikTok", "YouTube Shorts", "Reels", "X"].map(p => (
                  <Badge key={p} variant="outline" className="text-xs cursor-pointer hover:bg-muted" onClick={() => {
                    if (p === "TikTok" || p === "YouTube Shorts" || p === "Reels") setFormat("9:16");
                    else setFormat("16:9");
                    toast.info(`Format set for ${p}`);
                  }}>{p}</Badge>
                ))}
              </div>

              <Separator />

              {/* Ready-to-Post Native Export Pack (Zero-Key) */}
              <div className="space-y-2 rounded-md bg-muted/40 border border-border/60 p-2.5">
                <div className="text-xs font-medium">Ready-to-Post Pack (Zero-Key)</div>
                <p className="text-[11px] text-muted-foreground">
                  Exports 16:9 + 9:16 MP4 + peak-frame thumbnail .jpg and copies caption &amp; hashtags.
                </p>
                <Button
                  size="sm"
                  variant="secondary"
                  className="w-full text-xs"
                  disabled={exportingPack || !clip}
                  onClick={handleExportReadyPack}
                >
                  {exportingPack ? "Packaging..." : "Export Ready-to-Post Pack"}
                </Button>
                {lastExportPack && (
                  <div className="space-y-1 pt-1 text-[11px]">
                    <p
                      className="font-mono text-[10px] text-muted-foreground truncate"
                      title={lastExportPack.pack_dir || lastExportPack.folder_path || ""}
                    >
                      {lastExportPack.pack_dir || lastExportPack.folder_path || "Pack exported"}
                    </p>
                    <div className="flex gap-1">
                      <Button
                        variant="outline"
                        size="sm"
                        className="flex-1 h-6 text-[11px]"
                        onClick={() => {
                          const dir = lastExportPack.pack_dir || lastExportPack.folder_path;
                          if (dir) invoke("shell_open", { path: dir }).catch(() => {});
                        }}
                      >
                        Open Folder
                      </Button>
                      <Button
                        variant="ghost"
                        size="sm"
                        className="flex-1 h-6 text-[11px]"
                        onClick={() => {
                          const txt = lastExportPack.caption || [lastExportPack.caption_text, (lastExportPack.hashtags || []).join(" ")].filter(Boolean).join("\n\n");
                          navigator.clipboard?.writeText(txt).then(() => toast.success("Copied caption & hashtags")).catch(() => {});
                        }}
                      >
                        Copy Caption
                      </Button>
                    </div>
                  </div>
                )}
              </div>
            </EditorDrawer>

            {/* Active Overlays & Per-Overlay Inspector (accessible from any drawer) */}
            {compSegments.length > 0 && (
              <Card className={BENTO_CARD}>
                <CardContent className="p-3 space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="text-[11px] font-semibold">
                      Added Overlays &amp; Audio ({compSegments.length})
                    </span>
                    <Button
                      variant="secondary"
                      size="sm"
                      className="text-[11px] h-6 px-2"
                      disabled={renderingPreview}
                      onClick={() => handleRenderPreview()}
                    >
                      {renderingPreview ? "Rendering..." : "Render Overlays"}
                    </Button>
                  </div>
                  <div className="space-y-1 max-h-36 overflow-y-auto">
                    {compSegments.map(seg => {
                      const visual = isVisualOverlayItem(seg);
                      const isSel = selectedOverlay?.id === seg.id;
                      return (
                        <div
                          key={seg.id}
                          className={`flex items-center justify-between rounded px-2 py-1 text-[11px] ${
                            visual ? "cursor-pointer" : ""
                          } ${isSel ? "bg-primary/15 border border-primary/50" : "bg-muted/50"}`}
                          onClick={() => {
                            if (visual) {
                              setSelectedOverlayId(seg.id);
                              setViewMode(prev => (prev !== "original" ? "original" : prev));
                            }
                          }}
                        >
                          <span className="truncate">
                            {seg.type}: {overlayDisplayLabel(seg)}
                          </span>
                          <Button
                            variant="ghost"
                            size="sm"
                            className="h-5 px-1 text-[11px]"
                            onClick={e => {
                              e.stopPropagation();
                              setCompSegments(prev => prev.filter(x => x.id !== seg.id));
                              if (selectedOverlayId === seg.id) setSelectedOverlayId(null);
                            }}
                          >
                            Remove
                          </Button>
                        </div>
                      );
                    })}
                  </div>

                  {/* Per-Overlay Inspector (Scale, Timing, Effect & Paired SFX) */}
                  {selectedOverlay && (
                    <div className="rounded-md bg-muted/40 border border-border/70 p-2 space-y-2">
                      <div className="flex items-center justify-between gap-1">
                        <span className="text-[11px] font-semibold truncate">
                          Overlay: {overlayDisplayLabel(selectedOverlay)}
                        </span>
                        <span className="text-[10px] font-mono text-muted-foreground shrink-0">
                          {Math.round(selectedOverlay.x * 100)}%, {Math.round(selectedOverlay.y * 100)}%
                        </span>
                      </div>
                      <div className="space-y-1">
                        <div className="flex items-center justify-between text-[11px]">
                          <span className="text-muted-foreground">Scale</span>
                          <span className="tabular-nums">{Math.round(selectedOverlay.scale * 100)}%</span>
                        </div>
                        <input
                          type="range"
                          aria-label="Overlay Scale"
                          min={10}
                          max={100}
                          step={1}
                          value={Math.round(selectedOverlay.scale * 100)}
                          onChange={e =>
                            updateOverlayItem(selectedOverlay.id, {
                              scale: Math.min(1.0, Math.max(0.1, Number(e.target.value) / 100)),
                            })
                          }
                          className="w-full"
                        />
                      </div>
                      <div className="grid grid-cols-2 gap-1.5">
                        <label className="space-y-0.5">
                          <span className="text-[10px] text-muted-foreground block">Start (s)</span>
                          <input
                            type="number"
                            aria-label="Overlay Start (s)"
                            min={0}
                            step={0.1}
                            value={selectedOverlay.start_s}
                            onChange={e =>
                              updateOverlayItem(selectedOverlay.id, {
                                start_s: Math.max(0, Number(e.target.value) || 0),
                              })
                            }
                            className="w-full text-[11px] bg-background border border-border rounded px-1.5 py-0.5 tabular-nums"
                          />
                        </label>
                        <label className="space-y-0.5">
                          <span className="text-[10px] text-muted-foreground block">Duration (s)</span>
                          <input
                            type="number"
                            aria-label="Overlay Duration (s)"
                            min={0.2}
                            step={0.1}
                            value={selectedOverlay.duration_s}
                            onChange={e =>
                              updateOverlayItem(selectedOverlay.id, {
                                duration_s: Math.max(0.2, Number(e.target.value) || 0.2),
                              })
                            }
                            className="w-full text-[11px] bg-background border border-border rounded px-1.5 py-0.5 tabular-nums"
                          />
                        </label>
                      </div>
                      <div className="space-y-1">
                        <label className="text-[10px] text-muted-foreground block">Overlay Effect</label>
                        <select
                          aria-label="Overlay Effect"
                          className="w-full text-[11px] bg-background border border-border rounded px-1.5 py-1"
                          value={selectedOverlay.effect}
                          onChange={e =>
                            updateOverlayItem(selectedOverlay.id, {
                              effect: e.target.value as OverlayEffect,
                            })
                          }
                        >
                          {OVERLAY_EFFECTS.map(eff => (
                            <option key={eff.id} value={eff.id}>{eff.label}</option>
                          ))}
                        </select>
                      </div>
                      <div className="space-y-1">
                        <label className="text-[10px] text-muted-foreground block">Paired Sound FX</label>
                        <select
                          aria-label="Overlay Paired SFX"
                          className="w-full text-[11px] bg-background border border-border rounded px-1.5 py-1"
                          value={selectedOverlay.paired_sfx}
                          onChange={e =>
                            updateOverlayItem(selectedOverlay.id, {
                              paired_sfx: e.target.value as OverlayPairedSfx,
                            })
                          }
                        >
                          {OVERLAY_PAIRED_SFX.map(sfx => (
                            <option key={sfx.id} value={sfx.id}>{sfx.label}</option>
                          ))}
                        </select>
                      </div>
                    </div>
                  )}
                </CardContent>
              </Card>
            )}

            {/* Primary Preview Render CTA */}
            <Button
              className="w-full text-xs"
              variant="secondary"
              disabled={renderingPreview || !clip}
              onClick={() => handleRenderPreview()}
            >
              {renderingPreview ? "Rendering Preview..." : "Apply & Render Preview"}
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}
