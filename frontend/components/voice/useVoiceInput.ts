"use client";

/**
 * Voice capture for the topic portal.
 *
 * Records from the microphone, sends the clip to /transcribe, hands back what
 * was said. It knows nothing about topics — the caller decides what the words
 * are for, so the same hook works anywhere voice input turns up later.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { transcribe } from "@/lib/api";

export type VoiceState = "idle" | "recording" | "transcribing";

/** A spoken topic is a sentence. Anything longer is a stuck button. */
const MAX_SECONDS = 30;

/**
 * The first container the browser actually supports.
 *
 * Chrome and Firefox record webm/opus; Safari records mp4/aac and returns
 * false for every webm type. Asking rather than assuming is the difference
 * between working on Safari and silently producing an empty blob.
 */
function pickMimeType(): string | undefined {
  if (typeof MediaRecorder === "undefined") return undefined;
  const candidates = [
    "audio/webm;codecs=opus",
    "audio/webm",
    "audio/mp4",
    "audio/ogg;codecs=opus",
  ];
  return candidates.find((t) => MediaRecorder.isTypeSupported(t));
}

export function useVoiceInput(onText: (text: string) => void) {
  const [state, setState] = useState<VoiceState>("idle");
  const [error, setError] = useState<string | null>(null);
  const [supported, setSupported] = useState(false);

  const recorderRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<BlobPart[]>([]);
  const stopTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  // Guards the async gap between "stop" and the upload resolving: a component
  // that unmounts mid-flight must not call setState afterwards.
  const alive = useRef(true);

  useEffect(() => {
    alive.current = true;
    setSupported(
      typeof navigator !== "undefined" &&
        !!navigator.mediaDevices?.getUserMedia &&
        !!pickMimeType(),
    );
    return () => {
      alive.current = false;
    };
  }, []);

  /** Release the mic. Without this the browser's recording indicator stays on. */
  const releaseMic = useCallback(() => {
    recorderRef.current?.stream.getTracks().forEach((t) => t.stop());
    recorderRef.current = null;
    if (stopTimer.current) {
      clearTimeout(stopTimer.current);
      stopTimer.current = null;
    }
  }, []);

  const stop = useCallback(() => {
    if (recorderRef.current?.state === "recording") recorderRef.current.stop();
  }, []);

  const start = useCallback(async () => {
    setError(null);
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch {
      // Denied, dismissed, or no input device. All the same to the reader:
      // the button did not work and they need to know why in one line.
      if (alive.current) {
        setError("Microphone permission is needed to speak a topic.");
        setState("idle");
      }
      return;
    }

    const mimeType = pickMimeType();
    const recorder = new MediaRecorder(stream, mimeType ? { mimeType } : undefined);
    recorderRef.current = recorder;
    chunksRef.current = [];

    recorder.ondataavailable = (e) => {
      if (e.data.size > 0) chunksRef.current.push(e.data);
    };

    recorder.onstop = async () => {
      releaseMic();
      const blob = new Blob(chunksRef.current, { type: mimeType || "audio/webm" });
      chunksRef.current = [];

      // A tap rather than a press. Nothing was said, so nothing is sent — the
      // round trip would only come back to tell us the same thing.
      if (blob.size < 1200) {
        if (alive.current) setState("idle");
        return;
      }

      if (alive.current) setState("transcribing");
      try {
        const res = await transcribe(blob);
        if (!alive.current) return;
        if (res.success && res.text) onText(res.text);
        else setError(res.error ?? "Could not understand the audio");
      } catch (e) {
        if (alive.current) {
          setError(e instanceof Error ? e.message : "Could not reach the server");
        }
      } finally {
        if (alive.current) setState("idle");
      }
    };

    recorder.start();
    setState("recording");
    // A ceiling, so a forgotten recording does not run until the tab closes.
    stopTimer.current = setTimeout(stop, MAX_SECONDS * 1000);
  }, [onText, releaseMic, stop]);

  const toggle = useCallback(() => {
    if (state === "recording") stop();
    else if (state === "idle") void start();
    // Mid-transcription the button does nothing: there is already a clip in
    // flight, and starting a second one would race it into the same field.
  }, [state, start, stop]);

  useEffect(() => () => releaseMic(), [releaseMic]);

  return { state, error, supported, toggle, dismissError: () => setError(null) };
}
