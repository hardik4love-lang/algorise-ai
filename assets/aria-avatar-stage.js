import { TalkingHead } from "talkinghead";

const instances = new Map();
let studioRecorder = null;

function normalizeSpeechWords(words, wtimes, wdurations) {
  // TalkingHead's English phoneme viseme module reads Latin tokens reliably; map empty tokens safely.
  const outW = [];
  const outT = [];
  const outD = [];
  for (let i = 0; i < (words || []).length; i++) {
    let tok = String(words[i] || "").trim();
    if (!/[A-Za-z0-9]/.test(tok)) {
      tok = "aa";
    }
    outW.push(tok);
    outT.push(Number((wtimes && wtimes[i]) || i * 250));
    outD.push(Math.max(70, Number((wdurations && wdurations[i]) || 200)));
  }
  return { words: outW, wtimes: outT, wdurations: outD };
}

export async function mountAriaAvatar(containerId, statusElId) {
  if (instances.has(containerId)) return instances.get(containerId);
  const el = document.getElementById(containerId);
  const st = statusElId ? document.getElementById(statusElId) : null;
  if (!el) return null;

  if (st) st.textContent = "Loading 3D Aria...";
  try {
    const head = new TalkingHead(el, {
      ttsEndpoint: null,
      lipsyncModules: ["en"],
      cameraView: "head",
      cameraDistance: 0.25,
      cameraY: -0.02,
      cameraRotateY: 0,
      lightAmbientColor: 0xffffff,
      lightAmbientIntensity: 0.75,
      lightDirectColor: 0xfff5eb,
      lightDirectIntensity: 1.85,
      lightDirectPhi: 1.2,
      lightDirectTheta: 0.4,
      lightSpotIntensity: 0.5,
      avatarMood: "happy",
      avatarIdleEyeContact: 0.85,
      avatarIdleHeadMove: 0.65,
      avatarSpeakingEyeContact: 0.92,
      avatarSpeakingHeadMove: 0.72,
    });
    let loaded = false;
    let lastErr = null;
    for (let attempt = 0; attempt < 2; attempt++) {
      try {
        await head.showAvatar(
          {
            url: "/assets/vendor/talkinghead/avaturn.glb?v=3",
            body: "F",
            avatarMood: "happy",
            lipsyncLang: "en",
          },
          (ev) => {
            if (st && ev && ev.lengthComputable && ev.total > 0) {
              const pct = Math.min(99, Math.round((ev.loaded / ev.total) * 100));
              st.textContent = `Loading 3D Aria · ${pct}%`;
            }
          }
        );
        loaded = true;
        break;
      } catch (e) {
        lastErr = e;
        await new Promise((r) => setTimeout(r, 1200));
      }
    }
    if (!loaded) throw lastErr || new Error("Avatar load failed");
    head.lookAtCamera(60000);
    instances.set(containerId, head);
    if (st) st.textContent = "Aria 3D Live · Ready";
    return head;
  } catch (err) {
    if (st) st.textContent = "3D WebGL unavailable (audio active)";
    console.warn("Aria 3D mount skipped:", err);
    return null;
  }
}

export function pauseAriaAvatar(containerId) {
  const head = instances.get(containerId);
  if (head && typeof head.stop === "function" && head.isRunning) {
    head.stop();
  }
}

export function resumeAriaAvatar(containerId) {
  const head = instances.get(containerId);
  if (head && typeof head.start === "function" && !head.isRunning) {
    head.start();
  }
}

export async function speakTtsOnAvatar(containerId, statusElId, captionElId, ttsPayload, rawText) {
  const cap = captionElId ? document.getElementById(captionElId) : null;
  const st = statusElId ? document.getElementById(statusElId) : null;
  if (cap && rawText) cap.textContent = rawText;

  let head = instances.get(containerId);
  if (!head) {
    head = await mountAriaAvatar(containerId, statusElId);
  }
  if (head && typeof head.start === "function" && !head.isRunning) {
    head.start();
  }
  const b64 = ttsPayload && ttsPayload.audio_b64;
  if (!b64) return false;

  const bytes = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
  if (head && head.audioCtx) {
    try {
      if (head.audioCtx.state === "suspended") {
        await head.audioCtx.resume().catch(() => {});
      }
      const audioBuf = await head.audioCtx.decodeAudioData(bytes.buffer.slice(0));
      const cues = normalizeSpeechWords(ttsPayload.words, ttsPayload.wtimes, ttsPayload.wdurations);
      head.lookAtCamera(30000);
      if (st) st.textContent = `Speaking · ${ttsPayload.voice_engine || "Neural Voice"}`;
      head.speakAudio(
        {
          audio: audioBuf,
          words: cues.words,
          wtimes: cues.wtimes,
          wdurations: cues.wdurations,
        },
        {},
        () => {
          if (st) st.textContent = "Aria 3D Live · Ready";
        }
      );
      return true;
    } catch (err) {
      console.warn("TalkingHead audio playback fallback:", err);
    }
  }

  // HTMLAudioElement fallback if WebGL context unavailable
  const blobUrl = URL.createObjectURL(new Blob([bytes], { type: ttsPayload.mime_type || "audio/mpeg" }));
  const audio = new Audio(blobUrl);
  audio.onended = () => URL.revokeObjectURL(blobUrl);
  await audio.play().catch(() => {});
  return true;
}

export async function recordLive3DTalkingReel(containerId, statusElId, ttsPayload, options) {
  const opts = options || {};
  const head = await mountAriaAvatar(containerId, statusElId);
  resumeAriaAvatar(containerId);
  const st = statusElId ? document.getElementById(statusElId) : null;
  const container = document.getElementById(containerId);
  const glCanvas = container ? container.querySelector("canvas") : null;
  if (!head || !glCanvas || typeof MediaRecorder === "undefined" || typeof glCanvas.captureStream !== "function") {
    throw new Error("Live 3D Canvas MediaRecorder is unavailable in this browser.");
  }

  let audioBytes;
  if (ttsPayload.audio_b64) {
    audioBytes = Uint8Array.from(atob(ttsPayload.audio_b64), (c) => c.charCodeAt(0));
  } else if (ttsPayload.audio_url) {
    const resp = await fetch(ttsPayload.audio_url);
    audioBytes = new Uint8Array(await resp.arrayBuffer());
  } else {
    throw new Error("Missing neural audio payload for 3D reel recording.");
  }

  if (head.audioCtx.state === "suspended") {
    await head.audioCtx.resume();
  }
  const audioBuf = await head.audioCtx.decodeAudioData(audioBytes.buffer.slice(0));
  const cues = normalizeSpeechWords(ttsPayload.words, ttsPayload.wtimes, ttsPayload.wdurations);

  // Composite WebGL 3D Talking Aria + bottom caption overlay cleanly on 540x960 canvas
  const compCanvas = document.createElement("canvas");
  compCanvas.width = 540;
  compCanvas.height = 960;
  const ctx = compCanvas.getContext("2d");

  const audioDest = head.audioCtx.createMediaStreamDestination();
  const tapGain = head.audioCtx.createGain();
  tapGain.gain.value = 1.0;
  if (head.audioGainNode) {
    head.audioGainNode.connect(audioDest);
  }

  const videoStream = compCanvas.captureStream(24);
  const tracks = [...videoStream.getVideoTracks(), ...audioDest.stream.getAudioTracks()];
  const combined = new MediaStream(tracks);
  const mimeType = MediaRecorder.isTypeSupported("video/mp4")
    ? "video/mp4"
    : (MediaRecorder.isTypeSupported("video/webm;codecs=vp9,opus") ? "video/webm;codecs=vp9,opus" : "video/webm");

  const chunks = [];
  studioRecorder = new MediaRecorder(combined, { mimeType, videoBitsPerSecond: 1_800_000 });
  const startMs = performance.now();
  const totalMs = Math.max(2500, Math.round(audioBuf.duration * 1000) + 300);
  let rafId = 0;

  function paintComposite() {
    const elapsed = performance.now() - startMs;
    const pct = Math.min(1.0, elapsed / totalMs);
    ctx.fillStyle = "#091124";
    ctx.fillRect(0, 0, 540, 960);

    // Draw live WebGL 3D Talking Aria frame centered
    const aspectSrc = glCanvas.width / Math.max(1, glCanvas.height);
    const drawW = 540;
    const drawH = Math.max(760, Math.round(540 / aspectSrc));
    ctx.drawImage(glCanvas, 0, 0, drawW, drawH);

    // Subtle dark gradient scrim at bottom for readable captions
    const grad = ctx.createLinearGradient(0, 620, 0, 960);
    grad.addColorStop(0, "rgba(7,11,22,0)");
    grad.addColorStop(1, "rgba(7,11,22,0.92)");
    ctx.fillStyle = grad;
    ctx.fillRect(0, 620, 540, 340);

    // Top badge
    ctx.fillStyle = "rgba(11,17,32,0.85)";
    ctx.fillRect(18, 16, 265, 32);
    ctx.fillStyle = "#34D399";
    ctx.font = "bold 13px Inter, sans-serif";
    ctx.fillText("ARIA 3D TALKING STUDIO · 9:16", 30, 37);

    // Progress bar
    ctx.fillStyle = "rgba(255,255,255,0.2)";
    ctx.fillRect(18, 8, 504, 4);
    ctx.fillStyle = "#10B981";
    ctx.fillRect(18, 8, 504 * pct, 4);

    // Brand label + spoken word indicator
    ctx.fillStyle = "#34D399";
    ctx.font = "bold 18px Inter, sans-serif";
    ctx.fillText(String(opts.brandName || "ALGORISE AI").slice(0, 28).toUpperCase(), 24, 710);

    // Live karaoke subtitle window synced to WordBoundary timestamps
    let activeIdx = 0;
    for (let i = 0; i < cues.wtimes.length; i++) {
      if (elapsed >= cues.wtimes[i]) activeIdx = i;
    }
    const winStart = Math.max(0, activeIdx - 3);
    const snippet = cues.words.slice(winStart, winStart + 10).join(" ");
    ctx.fillStyle = "#FDE047";
    ctx.font = "bold 23px Inter, sans-serif";
    const line1 = snippet.slice(0, 34);
    const line2 = snippet.slice(34, 68).trim();
    ctx.fillText(line1, 24, 755);
    if (line2) {
      ctx.fillStyle = "#FFFFFF";
      ctx.fillText(line2, 24, 788);
    }

    // Bottom CTA bar
    ctx.fillStyle = pct > 0.8 ? "#2563EB" : "#0F172A";
    ctx.fillRect(20, 880, 500, 52);
    ctx.fillStyle = "#FFFFFF";
    ctx.font = "bold 15px Inter, sans-serif";
    ctx.fillText(String(opts.ctaText || "algorise-ai.com").slice(0, 48), 34, 911);

    if (elapsed < totalMs) {
      rafId = requestAnimationFrame(paintComposite);
    }
  }

  return new Promise((resolve, reject) => {
    studioRecorder.ondataavailable = (ev) => {
      if (ev.data && ev.data.size > 0) chunks.push(ev.data);
    };
    studioRecorder.onerror = (ev) => {
      cancelAnimationFrame(rafId);
      reject(new Error("Recording error"));
    };
    studioRecorder.onstop = () => {
      cancelAnimationFrame(rafId);
      if (head.audioGainNode) {
        try { head.audioGainNode.disconnect(audioDest); } catch (_) {}
      }
      const ext = mimeType.includes("mp4") ? "mp4" : "webm";
      const blob = new Blob(chunks, { type: mimeType });
      if (st) st.textContent = `Recorded Live 3D Talking Video (.${ext})`;
      resolve({ blob, ext, mimeType });
    };

    if (st) st.textContent = "Recording Live 3D Lip-Synced Video...";
    studioRecorder.start(250);
    paintComposite();
    head.speakAudio(
      { audio: audioBuf, words: cues.words, wtimes: cues.wtimes, wdurations: cues.wdurations },
      {},
      () => {
        setTimeout(() => {
          if (studioRecorder && studioRecorder.state === "recording") {
            studioRecorder.stop();
          }
        }, 350);
      }
    );
    setTimeout(() => {
      if (studioRecorder && studioRecorder.state === "recording") {
        studioRecorder.stop();
      }
    }, totalMs + 800);
  });
}

window.AriaAvatarBridge = {
  mountAriaAvatar,
  pauseAriaAvatar,
  resumeAriaAvatar,
  speakTtsOnAvatar,
  recordLive3DTalkingReel,
};
