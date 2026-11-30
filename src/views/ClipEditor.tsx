import { useState, useEffect, useRef, useMemo, useCallback } from "react";
import { invoke, convertFileSrc } from "@tauri-apps/api/core";
import { save } from "@tauri-apps/plugin-dialog";
import { useNavigate, useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Tabs, TabsList, TabsTrigger, TabsContent } from "@/components/ui/tabs";
import { Separator } from "@/components/ui/separator";
import { Switch } from "@/components/ui/switch";
import type { Clip, KeyMoment, SegmentSource } from "@/types";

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

function AudioBrowser({ onAdd }: { onAdd: (source: SegmentSource) => void }) {
  const [tab, setTab] = useState<"sfx" | "trending" | "freesound">("sfx");
  const [sfxList, setSfxList] = useState<Array<{ id: string; name: string; path: string; size_kb: number }>>([]);
  const [trendingSounds, setTrendingSounds] = useState<Array<{ title: string; author?: string; artist?: string; rank?: number; user_count?: number; play_url: string }>>([]);
  const [freesoundQuery, setFreesoundQuery] = useState("gaming");
  const [freesoundList, setFreesoundList] = useState<Array<{ id: number; name: string; username: string; duration: number; previewUrl: string }>>([]);
  const [loading, setLoading] = useState(false);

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
        onAdd({ type: "audio", url: picked, name, artist: "Local File" } as SegmentSource);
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
        <div className="space-y-1 max-h-48 overflow-y-auto">
          {sfxList.length === 0 && <p className="text-xs text-muted-foreground">No sound effects loaded. Check clip processing status.</p>}
          {sfxList.map(s => (
            <div key={s.id} className="flex items-center justify-between bg-muted/50 rounded px-2 py-1">
              <span className="text-xs">{s.name}</span>
              <div className="flex gap-1">
                <Button variant="ghost" size="sm" className="text-xs h-5 px-1" onClick={() => {
                  const audio = new Audio(convertFileSrc(s.path));
                  audio.play().catch(() => toast.error("Cannot play audio"));
                }}>Play</Button>
                <Button variant="ghost" size="sm" className="text-xs h-5 px-1" onClick={() => { onAdd({ type: "sfx", preset_id: s.id, name: s.name }); toast.success(`Added ${s.name} — click Apply & Render Preview`); }}>Add</Button>
              </div>
            </div>
          ))}
        </div>
      )}

      {tab === "trending" && (
        <div className="space-y-1 max-h-48 overflow-y-auto">
          {loading && <p className="text-xs text-muted-foreground">Loading trending sounds...</p>}
          {!loading && trendingSounds.length === 0 && <p className="text-xs text-muted-foreground">No trending sounds. Set ScrapeBadger API key in Settings.</p>}
          {trendingSounds.map((s, i) => {
            const creator = s.author || s.artist || "TikTok Audio";
            const uses = typeof s.user_count === "number" ? `${(s.user_count / 1000).toFixed(0)}K uses` : "";
            return (
              <div key={i} className="flex items-center justify-between bg-muted/50 rounded px-2 py-1">
                <div className="min-w-0 flex-1">
                  <p className="text-xs font-medium truncate">{s.title}</p>
                  <p className="text-xs text-muted-foreground truncate">{creator}{uses ? ` · ${uses}` : ""}</p>
                </div>
                <div className="flex gap-1 shrink-0">
                  <Button variant="ghost" size="sm" className="text-xs h-5 px-1" onClick={() => {
                    const audio = new Audio(s.play_url);
                    audio.play().catch(() => toast.error("Cannot play preview stream"));
                  }}>Play</Button>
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
            {freesoundList.map(s => (
              <div key={s.id} className="flex items-center justify-between bg-muted/50 rounded px-2 py-1">
                <div className="min-w-0 flex-1">
                  <p className="text-xs font-medium truncate">{s.name}</p>
                  <p className="text-[11px] text-muted-foreground truncate">{s.username} · {s.duration.toFixed(1)}s</p>
                </div>
                <div className="flex gap-1 shrink-0">
                  <Button variant="ghost" size="sm" className="text-xs h-5 px-1" onClick={() => {
                    const audio = new Audio(s.previewUrl);
                    audio.play().catch(() => toast.error("Cannot play audio"));
                  }}>Play</Button>
                  <Button variant="ghost" size="sm" className="text-xs h-5 px-1" onClick={() => { onAdd({ type: "audio", url: s.previewUrl, name: s.name, artist: s.username }); toast.success(`Added "${s.name}"`); }}>Add</Button>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

function GiphyBrowser({ onAdd }: { onAdd: (source: SegmentSource) => void }) {
  const [kind, setKind] = useState<"gifs" | "stickers">("gifs");
  const [query, setQuery] = useState("");
  const [offset, setOffset] = useState(0);
  const [results, setResults] = useState<Array<{ id: string; title: string; url: string; preview: string }>>([]);
  const [loading, setLoading] = useState(false);

  const search = async (q: string, mediaKind: "gifs" | "stickers" = kind, nextOffset = 0, append = false) => {
    setLoading(true);
    try {
      const key = await invoke<string | null>("get_preference", { key: "giphy_api_key" }).catch(() => null);
      if (!key) { toast.error("Set GIPHY API key in Settings first"); setLoading(false); return; }
      const endpoint = q ? `${mediaKind}/search` : `${mediaKind}/trending`;
      const result = await invoke<{ data: Array<{ id: string; title: string; images: { fixed_height: { url: string }; fixed_height_still: { url: string } } }> }>(
        "proxy_giphy", { endpoint, query: q || "", apiKey: key, offset: nextOffset }
      );
      const mapped = (result.data || []).map(g => ({
        id: g.id,
        title: g.title || "GIF",
        url: g.images?.fixed_height?.url || "",
        preview: g.images?.fixed_height_still?.url || g.images?.fixed_height?.url || "",
      })).filter(g => Boolean(g.url));
      setResults(prev => append ? [...prev, ...mapped] : mapped);
      setOffset(nextOffset);
    } catch (e) { toast.error(`GIPHY error: ${e}`); }
    setLoading(false);
  };

  useEffect(() => { search("", kind, 0, false); }, [kind]);

  return (
    <div className="space-y-2">
      <div className="flex gap-1">
        <Button variant={kind === "gifs" ? "default" : "outline"} size="sm" className="text-xs flex-1 h-7" onClick={() => setKind("gifs")}>GIFs</Button>
        <Button variant={kind === "stickers" ? "default" : "outline"} size="sm" className="text-xs flex-1 h-7" onClick={() => setKind("stickers")}>Stickers</Button>
      </div>
      <div className="flex gap-1">
        <input type="text" aria-label="Search GIPHY" className="flex-1 text-xs bg-muted border border-border rounded px-2 py-1" placeholder={kind === "stickers" ? "Search Stickers..." : "Search GIFs..."}
          value={query} onChange={e => setQuery(e.target.value)} onKeyDown={e => { if (e.key === "Enter") search(query, kind, 0, false); }} />
        <Button variant="outline" size="sm" className="text-xs" onClick={() => search(query, kind, 0, false)}>Search</Button>
      </div>
      <div className="grid grid-cols-3 gap-1 max-h-48 overflow-y-auto">
        {loading && results.length === 0 && <p className="col-span-3 text-xs text-muted-foreground">Loading...</p>}
        {results.map(g => (
          <div key={`${g.id}-${g.url}`} className="relative group cursor-pointer rounded overflow-hidden bg-muted/40" onClick={() => {
            onAdd(kind === "stickers"
              ? { type: "sticker", giphy_id: g.id, url: g.url }
              : { type: "gif", giphy_id: g.id, url: g.url, width: 320, height: 320 }
            );
            toast.success(`Added ${kind === "stickers" ? "Sticker" : "GIF"} "${g.title}" — click Apply & Render Preview`);
          }}>
            <img src={g.preview || g.url} alt={g.title} className="w-full h-16 object-cover" loading="lazy" />
            <div className="pointer-events-none absolute inset-0 bg-black/50 opacity-0 group-hover:opacity-100 flex items-center justify-center transition-opacity">
              <span className="text-white text-xs">Add</span>
            </div>
          </div>
        ))}
      </div>
      {results.length > 0 && (
        <Button variant="ghost" size="sm" className="w-full text-xs h-6" disabled={loading} onClick={() => search(query, kind, offset + 20, true)}>
          {loading ? "Loading..." : "Load More"}
        </Button>
      )}
    </div>
  );
}

export function ClipEditor() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const clipId = searchParams.get("clipId");

  const [clip, setClip] = useState<Clip | null>(null);
  const [moments, setMoments] = useState<KeyMoment[]>([]);
  const [compSegments, setCompSegments] = useState<Array<{ id: string; type: string; source: SegmentSource }>>([]);
  const [audioTracks, setAudioTracks] = useState<AudioTrackItem[]>([]);
  const [loadingTracks, setLoadingTracks] = useState(false);

  const [viewMode, setViewMode] = useState<"original" | "ai" | "custom">("original");
  const [customPreviewPath, setCustomPreviewPath] = useState<string | null>(null);
  const [renderingPreview, setRenderingPreview] = useState(false);
  const [generatingAiEdit, setGeneratingAiEdit] = useState(false);

  const [format, setFormat] = useState<"16:9" | "9:16">("16:9");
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

  const [exportCodec, setExportCodec] = useState<"h264" | "hevc">("h264");
  const [exportQuality, setExportQuality] = useState<"original" | "1080p" | "4k">("original");
  const [editorTab, setEditorTab] = useState("effects");
  const [exporting, setExporting] = useState(false);

  const videoRef = useRef<HTMLVideoElement>(null);
  // Multi-track synced HTMLAudioElement + Web Audio GainNode refs for real-time >100% boost!
  const audioCtxRef = useRef<AudioContext | null>(null);
  const trackNodesRef = useRef<Map<number, { el: HTMLAudioElement; gain: GainNode }>>(new Map());

  const addToComposition = (source: SegmentSource) => {
    setCompSegments(prev => [...prev, { id: crypto.randomUUID(), type: source.type, source }]);
  };

  useEffect(() => {
    if (!clipId) return;
    setCustomPreviewPath(null);
    setViewMode("original");
    setTrimStartOffset(0);
    setTrimEndOffset(0);

    invoke<Clip>("get_clip", { clipId }).then((c) => {
      setClip(c);
      const dur = Math.max(1, ((c.duration_ms ?? (c.end_time_ms - c.start_time_ms)) / 1000));
      setTrimEndOffset(Math.round(dur * 10) / 10);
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
      const el = new Audio(convertFileSrc(tr.path));
      el.crossOrigin = "anonymous";
      el.preload = "auto";
      const src = ctx.createMediaElementSource(el);
      const gain = ctx.createGain();
      gain.gain.value = tr.muted ? 0 : tr.volume;
      src.connect(gain);
      gain.connect(ctx.destination);
      prevNodes.set(tr.index, { el, gain });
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
        node.gain.gain.value = tr.muted ? 0 : tr.volume;
      }
    }
  }, [audioTracks]);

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

  const captionSegments = useMemo(() => parseTranscriptSegments(clip?.transcript_segments), [clip?.transcript_segments]);

  const activeCaptionText = useMemo(() => {
    if (!captionsOn || !clip || viewMode === "ai" || viewMode === "custom") return "";
    const absSec = (clip.start_time_ms / 1000) + currentTime;
    const hit = captionSegments.find(s => absSec >= s.start - 0.1 && absSec <= s.end + 0.15);
    if (!hit) return "";
    if (captionStyle === "hormozi") {
      const words = hit.text.trim().split(/\s+/);
      if (words.length <= 1) return hit.text.toUpperCase();
      const span = Math.max(0.2, hit.end - hit.start);
      const frac = Math.min(0.999, Math.max(0, (absSec - hit.start) / span));
      return words[Math.floor(frac * words.length)].toUpperCase();
    }
    return hit.text;
  }, [captionsOn, clip, viewMode, currentTime, captionSegments, captionStyle]);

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

  const handleRenderPreview = async (overrideVoice?: string) => {
    if (!clip) return;
    setRenderingPreview(true);
    toast.info("Rendering real-time H.264 preview with your effects...");
    try {
      const { startMs, endMs } = effectiveTrimRangeMs();
      const vMod = overrideVoice ?? voicePreset;
      const result = await invoke<{ preview_path: string }>("render_clip_preview", {
        options: {
          video_path: clip.source_video,
          start_ms: startMs,
          end_ms: endMs,
          vertical_crop: format === "9:16",
          crop_x: cropX,
          burn_captions: captionsOn,
          caption_style: captionStyle,
          caption_segments: captionSegments,
          voice_mod: vMod,
          transition,
          playback_speed: playbackSpeed,
          track_volumes: trackVolumesPayload(),
          overlays: compSegments.map(s => s.source),
          codec: "h264",
          quality: "original",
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
          crop_x: cropX,
          caption_style: captionStyle,
          caption_segments: captionSegments,
          voice_mod: voicePreset,
          transition,
          playback_speed: playbackSpeed,
          track_volumes: trackVolumesPayload(),
          overlays: compSegments.map(s => s.source),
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

  const handleSaveDraft = async () => {
    if (!clipId) return;
    try {
      const composition = JSON.stringify({
        format,
        cropX,
        captionsOn,
        trackSubject,
        voicePreset,
        captionStyle,
        transition,
        playbackSpeed,
        trimStartOffset,
        trimEndOffset,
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

  const updateTrack = (index: number, patch: Partial<AudioTrackItem>) => {
    setAudioTracks(prev => prev.map(t => t.index === index ? { ...t, ...patch } : t));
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

      {!clipId && (
        <Card>
          <CardContent className="py-12 text-center text-muted-foreground">
            No clip selected. Go to the Clips tab and click a clip to open it here.
          </CardContent>
        </Card>
      )}

      {clipId && (
        <div className="grid grid-cols-[1fr_290px] gap-4">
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

            <Card>
              <CardContent className="pt-4 space-y-3">
                {videoSrc ? (
                  <div className="relative flex justify-center bg-black rounded-lg overflow-hidden">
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
                      className="rounded-lg"
                      style={{
                        maxHeight: format === "16:9" ? 320 : 400,
                        aspectRatio: format === "16:9" ? "16/9" : "9/16",
                        objectFit: format === "9:16" ? "cover" : "contain",
                        objectPosition: `${Math.round(cropX * 100)}% 50%`,
                        background: "#000",
                        width: format === "9:16" ? 225 : "100%",
                      }}
                    />
                    {activeCaptionText && (
                      <div
                        data-testid="live-caption-overlay"
                        className="pointer-events-none absolute bottom-12 left-1/2 -translate-x-1/2 px-3 py-1 text-center max-w-[90%]"
                        style={
                          captionStyle === "bar"
                            ? { background: "rgba(0,0,0,0.75)", color: "#fff", fontSize: 16, fontWeight: 700, borderRadius: 4 }
                            : captionStyle === "karaoke"
                            ? { color: "#fde047", fontSize: 20, fontWeight: 800, textShadow: "0 2px 6px #000" }
                            : captionStyle === "hormozi"
                            ? { color: "#facc15", fontSize: 26, fontWeight: 900, textShadow: "0 3px 8px #000", letterSpacing: "0.04em" }
                            : { color: "#ffffff", fontSize: 19, fontWeight: 800, textShadow: "0 2px 6px #000" }
                        }
                      >
                        {activeCaptionText}
                      </div>
                    )}
                  </div>
                ) : (
                  <div className="aspect-video bg-muted rounded-lg flex items-center justify-center">
                    <span className="text-muted-foreground text-sm">No video loaded</span>
                  </div>
                )}

                {/* Real-Time Playback & Trim Controls */}
                <div className="flex items-center justify-between gap-3 flex-wrap text-xs">
                  <div className="flex items-center gap-2">
                    <Button size="sm" variant="outline" className="h-7 text-xs" onClick={togglePlay}>
                      {isPlaying ? "Pause" : "Play"}
                    </Button>
                    <span className="text-muted-foreground tabular-nums">
                      {currentTime.toFixed(1)}s / {clipDurationSec.toFixed(1)}s
                    </span>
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

                {format === "9:16" && (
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

                <div className="grid grid-cols-2 gap-3 text-xs">
                  <label className="flex items-center gap-2">
                    <span className="text-muted-foreground w-16">Trim In</span>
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
                    <span className="w-10 text-right tabular-nums">{trimStartOffset.toFixed(1)}s</span>
                  </label>
                  <label className="flex items-center gap-2">
                    <span className="text-muted-foreground w-16">Trim Out</span>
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
                    <span className="w-10 text-right tabular-nums">{trimEndOffset.toFixed(1)}s</span>
                  </label>
                </div>
              </CardContent>
            </Card>

            {/* Real-Time Multi-Track Audio Mixer */}
            <Card>
              <CardHeader className="py-2 flex flex-row items-center justify-between">
                <CardTitle className="text-sm">
                  Audio Track Mixer {audioTracks.length > 1 ? `(${audioTracks.length} tracks detected)` : ""}
                </CardTitle>
                {useLiveMultiTrackMixer && (
                  <Badge variant="outline" className="text-[11px] text-green-400 border-green-500/40">
                    Live Multi-Track Sync
                  </Badge>
                )}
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

            {/* Timeline with Multi-Color Semantic Key Moments */}
            <Card>
              <CardHeader className="py-2"><CardTitle className="text-sm">Timeline</CardTitle></CardHeader>
              <CardContent>
                <div className="space-y-1.5">
                  {clip && (
                    <div className="flex justify-between text-xs text-muted-foreground">
                      <span>{(clip.start_time_ms / 1000).toFixed(1)}s</span>
                      <span>{clip.duration_ms ? `${(clip.duration_ms / 1000).toFixed(1)}s duration` : ""}</span>
                      <span>{(clip.end_time_ms / 1000).toFixed(1)}s</span>
                    </div>
                  )}
                  <div className="relative h-8 bg-muted rounded overflow-hidden">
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

          {/* Right Sidebar: Effects, Audio, GIFs, Export */}
          <div className="space-y-3">
            <Tabs value={editorTab} onValueChange={setEditorTab}>
              <TabsList className="w-full">
                <TabsTrigger value="effects" className="flex-1 text-xs">Effects</TabsTrigger>
                <TabsTrigger value="audio" className="flex-1 text-xs">Audio</TabsTrigger>
                <TabsTrigger value="gifs" className="flex-1 text-xs">GIFs</TabsTrigger>
                <TabsTrigger value="export" className="flex-1 text-xs">Export</TabsTrigger>
              </TabsList>

              <TabsContent value="effects" className="space-y-3 mt-3">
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
                <div>
                  <label className="text-xs font-medium">Captions</label>
                  <div className="flex items-center justify-between mt-1">
                    <span className="text-xs text-muted-foreground">Burn-in captions</span>
                    <Switch checked={captionsOn} onCheckedChange={setCaptionsOn} />
                  </div>
                  {captionsOn && (
                    <select
                      aria-label="Caption Style"
                      className="w-full mt-1 text-xs bg-muted border border-border rounded px-2 py-1.5"
                      value={captionStyle}
                      onChange={e => setCaptionStyle(e.target.value)}
                    >
                      {CAPTION_STYLES.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
                    </select>
                  )}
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
                <Separator />
                <Button
                  className="w-full text-xs"
                  variant="secondary"
                  disabled={renderingPreview || !clip}
                  onClick={() => handleRenderPreview()}
                >
                  {renderingPreview ? "Rendering Preview..." : "Apply & Render Preview"}
                </Button>
              </TabsContent>

              <TabsContent value="audio" className="space-y-3 mt-3">
                <AudioBrowser onAdd={addToComposition} />
                {compSegments.length > 0 && (
                  <div className="space-y-1.5 pt-2 border-t border-border">
                    <div className="flex items-center justify-between">
                      <span className="text-[11px] font-medium">Added Overlays & Audio ({compSegments.length})</span>
                      <Button variant="secondary" size="sm" className="text-[11px] h-6 px-2" disabled={renderingPreview} onClick={() => handleRenderPreview()}>
                        {renderingPreview ? "Rendering..." : "Render Mix"}
                      </Button>
                    </div>
                    {compSegments.map(seg => (
                      <div key={seg.id} className="flex items-center justify-between bg-muted/50 rounded px-2 py-1 text-[11px]">
                        <span className="truncate">{seg.source.type}: {"name" in seg.source ? seg.source.name : ("giphy_id" in seg.source ? seg.source.giphy_id : seg.id)}</span>
                        <Button variant="ghost" size="sm" className="h-5 px-1 text-[11px]" onClick={() => setCompSegments(prev => prev.filter(x => x.id !== seg.id))}>Remove</Button>
                      </div>
                    ))}
                  </div>
                )}
              </TabsContent>

              <TabsContent value="gifs" className="space-y-3 mt-3">
                <GiphyBrowser onAdd={addToComposition} />
                {compSegments.length > 0 && (
                  <div className="space-y-1.5 pt-2 border-t border-border">
                    <div className="flex items-center justify-between">
                      <span className="text-[11px] font-medium">Added Overlays & Audio ({compSegments.length})</span>
                      <Button variant="secondary" size="sm" className="text-[11px] h-6 px-2" disabled={renderingPreview} onClick={() => handleRenderPreview()}>
                        {renderingPreview ? "Rendering..." : "Render Overlays"}
                      </Button>
                    </div>
                    {compSegments.map(seg => (
                      <div key={seg.id} className="flex items-center justify-between bg-muted/50 rounded px-2 py-1 text-[11px]">
                        <span className="truncate">{seg.source.type}: {"name" in seg.source ? seg.source.name : ("giphy_id" in seg.source ? seg.source.giphy_id : seg.id)}</span>
                        <Button variant="ghost" size="sm" className="h-5 px-1 text-[11px]" onClick={() => setCompSegments(prev => prev.filter(x => x.id !== seg.id))}>Remove</Button>
                      </div>
                    ))}
                  </div>
                )}
              </TabsContent>

              <TabsContent value="export" className="space-y-3 mt-3">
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
              </TabsContent>
            </Tabs>
          </div>
        </div>
      )}
    </div>
  );
}
