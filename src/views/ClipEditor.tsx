import { useState, useEffect, useRef } from "react";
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

function markerColor(type: string): string {
  if (type === "kill" || type === "multi_kill") return "bg-green-500";
  if (type === "death") return "bg-red-500";
  if (type === "reaction" || type === "audio_peak") return "bg-yellow-500";
  return "bg-blue-500";
}

function AudioBrowser({ onAdd }: { onAdd: (source: SegmentSource) => void }) {
  const [tab, setTab] = useState<"sfx" | "trending">("sfx");
  const [sfxList, setSfxList] = useState<Array<{ id: string; name: string; path: string; size_kb: number }>>([]);
  const [trendingSounds, setTrendingSounds] = useState<Array<{ title: string; artist: string; rank: number; user_count: number; play_url: string }>>([]);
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
      const result = await invoke<{ songs: typeof trendingSounds }>("proxy_trending_sounds", { apiKey: key });
      setTrendingSounds(result.songs || []);
    } catch (e) { toast.error(`Failed to load trending: ${e}`); }
    setLoading(false);
  };

  useEffect(() => { loadSfx(); }, []);

  return (
    <div className="space-y-2">
      <div className="flex gap-1">
        <Button variant={tab === "sfx" ? "default" : "outline"} size="sm" className="text-xs flex-1" onClick={() => setTab("sfx")}>Sound Effects</Button>
        <Button variant={tab === "trending" ? "default" : "outline"} size="sm" className="text-xs flex-1" onClick={() => { setTab("trending"); if (trendingSounds.length === 0) loadTrending(); }}>Trending</Button>
      </div>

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
                <Button variant="ghost" size="sm" className="text-xs h-5 px-1" onClick={() => { onAdd({ type: "sfx", preset_id: s.id, name: s.name }); toast.success(`Added ${s.name} to composition`); }}>Add</Button>
              </div>
            </div>
          ))}
        </div>
      )}

      {tab === "trending" && (
        <div className="space-y-1 max-h-48 overflow-y-auto">
          {loading && <p className="text-xs text-muted-foreground">Loading trending sounds...</p>}
          {!loading && trendingSounds.length === 0 && <p className="text-xs text-muted-foreground">No trending sounds. Set ScrapeBadger API key in Settings.</p>}
          {trendingSounds.map((s, i) => (
            <div key={i} className="flex items-center justify-between bg-muted/50 rounded px-2 py-1">
              <div className="min-w-0 flex-1">
                <p className="text-xs font-medium truncate">{s.title}</p>
                <p className="text-xs text-muted-foreground truncate">{s.artist} - {(s.user_count / 1000).toFixed(0)}K uses</p>
              </div>
              <div className="flex gap-1 shrink-0">
                <Button variant="ghost" size="sm" className="text-xs h-5 px-1" onClick={() => {
                  const audio = new Audio(s.play_url);
                  audio.play().catch(() => toast.error("Cannot play"));
                }}>Play</Button>
                <Button variant="ghost" size="sm" className="text-xs h-5 px-1" onClick={() => { onAdd({ type: "audio", url: s.play_url, name: s.title, artist: s.artist }); toast.success(`Added "${s.title}" to composition`); }}>Add</Button>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function GiphyBrowser({ onAdd }: { onAdd: (source: SegmentSource) => void }) {
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<Array<{ id: string; title: string; url: string; preview: string }>>([]);
  const [loading, setLoading] = useState(false);

  const search = async (q: string) => {
    setLoading(true);
    try {
      const key = await invoke<string | null>("get_preference", { key: "giphy_api_key" }).catch(() => null);
      if (!key) { toast.error("Set GIPHY API key in Settings first"); setLoading(false); return; }
      const endpoint = q ? "gifs/search" : "gifs/trending";
      const result = await invoke<{ data: Array<{ id: string; title: string; images: { fixed_height: { url: string }; fixed_height_still: { url: string } } }> }>(
        "proxy_giphy", { endpoint, query: q || "", apiKey: key }
      );
      setResults((result.data || []).map(g => ({
        id: g.id,
        title: g.title,
        url: g.images?.fixed_height?.url || "",
        preview: g.images?.fixed_height_still?.url || "",
      })));
    } catch (e) { toast.error(`GIPHY error: ${e}`); }
    setLoading(false);
  };

  useEffect(() => { search(""); }, []);

  return (
    <div className="space-y-2">
      <div className="flex gap-1">
        <input type="text" className="flex-1 text-xs bg-muted border border-border rounded px-2 py-1" placeholder="Search GIFs..."
          value={query} onChange={e => setQuery(e.target.value)} onKeyDown={e => { if (e.key === "Enter") search(query); }} />
        <Button variant="outline" size="sm" className="text-xs" onClick={() => search(query)}>Search</Button>
      </div>
      <div className="grid grid-cols-3 gap-1 max-h-48 overflow-y-auto">
        {loading && <p className="col-span-3 text-xs text-muted-foreground">Loading...</p>}
        {results.map(g => (
          <div key={g.id} className="relative group cursor-pointer rounded overflow-hidden" onClick={() => { onAdd({ type: "gif", giphy_id: g.id, url: g.url, width: 320, height: 320 }); toast.success(`Added GIF "${g.title}" as overlay`); }}>
            <img src={g.preview || g.url} alt={g.title} className="w-full h-16 object-cover" loading="lazy" />
            <div className="absolute inset-0 bg-black/50 opacity-0 group-hover:opacity-100 flex items-center justify-center transition-opacity">
              <span className="text-white text-xs">Add</span>
            </div>
          </div>
        ))}
      </div>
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

  const addToComposition = (source: SegmentSource) => {
    setCompSegments(prev => [...prev, { id: crypto.randomUUID(), type: source.type, source }]);
  };
  const [format, setFormat] = useState<"16:9" | "9:16">("16:9");
  const [captionsOn, setCaptionsOn] = useState(true);
  const [trackSubject, setTrackSubject] = useState(true);
  const [voicePreset, setVoicePreset] = useState("none");
  const [captionStyle, setCaptionStyle] = useState("bold");
  const [transition, setTransition] = useState("cut");
  const [editorTab, setEditorTab] = useState("effects");
  const [exporting, setExporting] = useState(false);
  const videoRef = useRef<HTMLVideoElement>(null);

  useEffect(() => {
    if (!clipId) return;
    invoke<Clip>("get_clip", { clipId }).then(setClip).catch(() => {});
    invoke<Array<Record<string, unknown>>>("get_clip_signals", { clipId }).then(signals => {
      setMoments(signals.map(s => ({
        timestamp_ms: (s.timestamp_ms as number) ?? 0,
        type: ((s.signal_type as string) ?? "event") as KeyMoment["type"],
        label: (s.signal_data as string) ?? "",
        confidence: (s.signal_value as number) ?? 0,
        signals: [s.signal_type as string],
      })));
    }).catch(() => {});
  }, [clipId]);

  const handleExport = async () => {
    if (!clip?.source_video) return;
    try {
      const outPath = await save({
        defaultPath: `${clip.title ?? "clip"}_export.mp4`,
        filters: [{ name: "Video", extensions: ["mp4"] }],
      });
      if (!outPath) return;
      setExporting(true);
      toast.info("Exporting clip via FFmpeg...");
      await invoke("export_clip", {
        videoPath: clip.source_video,
        startMs: clip.start_time_ms,
        endMs: clip.end_time_ms,
        outputPath: outPath,
        verticalCrop: format === "9:16",
        burnCaptions: captionsOn,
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
      const composition = JSON.stringify({ format, captionsOn, trackSubject, voicePreset, captionStyle, transition, moments, segments: compSegments });
      await invoke("save_composition", { clipId, compositionJson: composition, recipeId: null });
      toast.success("Draft saved");
    } catch (e) {
      toast.error(`Save failed: ${e}`);
    }
  };

  const handleDiscard = () => {
    navigate(-1);
  };

  const handlePreviewVoice = async () => {
    if (!clip?.source_video || voicePreset === "none") return;
    try {
      toast.info("Rendering voice preview...");
      const result = await invoke<Record<string, string>>("preview_effect", {
        videoPath: clip.source_video,
        effectType: "voice_mod",
        preset: voicePreset,
      });
      if (result.preview_path && videoRef.current) {
        videoRef.current.src = convertFileSrc(result.preview_path);
        videoRef.current.play();
      }
    } catch (e) {
      toast.error(`Preview failed: ${e}`);
    }
  };

  const hasExtractedClip = Boolean(clip?.clip_path);
  const videoSrc = clip?.clip_path ? convertFileSrc(clip.clip_path) : clip?.source_video ? convertFileSrc(clip.source_video) : undefined;

  const handleVideoLoadedMetadata = () => {
    if (!clip || hasExtractedClip || !videoRef.current) return;
    videoRef.current.currentTime = Math.max(0, clip.start_time_ms / 1000);
  };

  const handleVideoTimeUpdate = () => {
    if (!clip || hasExtractedClip || !videoRef.current) return;
    const endSec = clip.end_time_ms / 1000;
    if (endSec > 0 && videoRef.current.currentTime >= endSec) {
      videoRef.current.pause();
      videoRef.current.currentTime = Math.max(0, clip.start_time_ms / 1000);
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2 min-w-0">
          {clip?.game_id && <Badge variant="outline" className="capitalize shrink-0">{clip.game_id}</Badge>}
          <h2 className="text-2xl font-bold tracking-tight truncate">
            {clip ? `Edit: ${clip.title ?? "Untitled Clip"}` : "Editor"}
          </h2>
        </div>
        <div className="flex gap-2">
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
        <div className="grid grid-cols-[1fr_260px] gap-4">
          <div className="space-y-3">
            <div className="flex gap-2">
              <Button variant={format === "16:9" ? "default" : "outline"} size="sm" onClick={() => setFormat("16:9")}>Landscape</Button>
              <Button variant={format === "9:16" ? "default" : "outline"} size="sm" onClick={() => setFormat("9:16")}>Vertical</Button>
            </div>

            <Card>
              <CardContent className="pt-4">
                {videoSrc ? (
                  <video
                    key={clip?.id ?? videoSrc}
                    ref={videoRef}
                    src={videoSrc}
                    controls
                    onLoadedMetadata={handleVideoLoadedMetadata}
                    onTimeUpdate={handleVideoTimeUpdate}
                    className="w-full rounded-lg"
                    style={{
                      maxHeight: format === "16:9" ? 300 : 400,
                      aspectRatio: format === "16:9" ? "16/9" : "9/16",
                      objectFit: "contain",
                      background: "#000",
                      margin: "0 auto",
                      display: "block",
                      width: format === "9:16" ? 200 : "100%",
                    }}
                  />
                ) : (
                  <div className="aspect-video bg-muted rounded-lg flex items-center justify-center">
                    <span className="text-muted-foreground text-sm">No video loaded</span>
                  </div>
                )}
              </CardContent>
            </Card>

            <Card>
              <CardHeader className="py-2"><CardTitle className="text-sm">Timeline</CardTitle></CardHeader>
              <CardContent>
                <div className="space-y-1">
                  {clip && (
                    <div className="flex justify-between text-xs text-muted-foreground">
                      <span>{((clip.start_time_ms) / 1000).toFixed(1)}s</span>
                      <span>{clip.duration_ms ? `${(clip.duration_ms / 1000).toFixed(1)}s duration` : ""}</span>
                      <span>{((clip.end_time_ms) / 1000).toFixed(1)}s</span>
                    </div>
                  )}
                  <div className="relative h-8 bg-muted rounded overflow-hidden">
                    {moments.map((m, i) => {
                      const clipDur = clip ? clip.end_time_ms - clip.start_time_ms : 1;
                      const pos = clip ? ((m.timestamp_ms - clip.start_time_ms) / clipDur) * 100 : 0;
                      return (
                        <div
                          key={i}
                          className={`absolute top-1 w-2 h-2 rounded-full ${markerColor(m.type)} cursor-pointer`}
                          style={{ left: `${Math.max(0, Math.min(98, pos))}%` }}
                          title={`${m.label || m.type} @ ${(m.timestamp_ms / 1000).toFixed(1)}s`}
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
                  {moments.length === 0 && (
                    <p className="text-xs text-muted-foreground">No key moments detected for this clip.</p>
                  )}
                  {moments.length > 0 && (
                    <p className="text-xs text-muted-foreground">{moments.length} key moments (green=kill, red=death, yellow=reaction, blue=scene)</p>
                  )}
                </div>
              </CardContent>
            </Card>
          </div>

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
                  <select className="w-full mt-1 text-xs bg-muted border border-border rounded px-2 py-1.5" value={voicePreset} onChange={e => setVoicePreset(e.target.value)}>
                    {VOICE_PRESETS.map(v => <option key={v.id} value={v.id}>{v.name}</option>)}
                  </select>
                  {voicePreset !== "none" && (
                    <Button variant="ghost" size="sm" className="text-xs mt-1" onClick={handlePreviewVoice}>Preview</Button>
                  )}
                </div>
                <div>
                  <label className="text-xs font-medium">Captions</label>
                  <div className="flex items-center justify-between mt-1">
                    <span className="text-xs text-muted-foreground">Burn-in captions</span>
                    <Switch checked={captionsOn} onCheckedChange={setCaptionsOn} />
                  </div>
                  {captionsOn && (
                    <select className="w-full mt-1 text-xs bg-muted border border-border rounded px-2 py-1.5" value={captionStyle} onChange={e => setCaptionStyle(e.target.value)}>
                      {CAPTION_STYLES.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
                    </select>
                  )}
                </div>
                <div>
                  <label className="text-xs font-medium">Transitions</label>
                  <select className="w-full mt-1 text-xs bg-muted border border-border rounded px-2 py-1.5" value={transition} onChange={e => setTransition(e.target.value)}>
                    {TRANSITIONS.map(t => <option key={t.id} value={t.id}>{t.name}</option>)}
                  </select>
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-xs">Track subject (9:16)</span>
                  <Switch checked={trackSubject} onCheckedChange={setTrackSubject} />
                </div>
              </TabsContent>

              <TabsContent value="audio" className="space-y-3 mt-3">
                <AudioBrowser onAdd={addToComposition} />
              </TabsContent>

              <TabsContent value="gifs" className="space-y-3 mt-3">
                <GiphyBrowser onAdd={addToComposition} />
              </TabsContent>

              <TabsContent value="export" className="space-y-3 mt-3">
                <div>
                  <label className="text-xs font-medium">Format</label>
                  <select className="w-full mt-1 text-xs bg-muted border border-border rounded px-2 py-1.5">
                    <option>MP4 (H.264)</option>
                    <option>MP4 (HEVC)</option>
                  </select>
                </div>
                <div>
                  <label className="text-xs font-medium">Quality</label>
                  <select className="w-full mt-1 text-xs bg-muted border border-border rounded px-2 py-1.5">
                    <option>High (1080p)</option>
                    <option>Ultra (4K)</option>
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
