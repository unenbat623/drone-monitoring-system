"use client";

import { Pause, Play, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { type Recording, useApi } from "./api";
import { ResultState, shortId } from "./primitives";

type Frames = { width: number; height: number; fps: number; frames: string[] };

export function RecordingPreview({ record, close }: { record: Recording; close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const [playing, setPlaying] = useState(false);
  const source = useApi<Frames>("recordings/" + record.recording_id + "/preview");
  useEffect(() => { dialog.current?.showModal(); }, []);
  useEffect(() => {
    const preview = source.value;
    const context = canvas.current?.getContext("2d");
    if (!preview?.frames.length || !context) return;
    const image = context.createImageData(preview.width, preview.height);
    let index = 0;
    const draw = () => {
      const pixels = atob(preview.frames[index]);
      for (let pos = 0; pos < pixels.length; pos++) {
        const gray = pixels.charCodeAt(pos);
        image.data.set([gray, gray, gray, 255], pos * 4);
      }
      context.putImageData(image, 0, 0);
      index = (index + 1) % preview.frames.length;
    };
    draw();
    if (playing) {
      const timer = window.setInterval(draw, 1000 / preview.fps);
      return () => window.clearInterval(timer);
    }
  }, [source.value, playing]);

  return <dialog ref={dialog} className="preview-dialog" aria-label="Recording preview"
    onCancel={event => { event.preventDefault(); close(); }}>
    <div className="panel-head"><div><h2>Recording preview</h2><p className="mono">{shortId(record.recording_id)}</p></div>
      <button className="button icon" aria-label="Close preview" onClick={close}><X size={18} /></button></div>
    {source.value ? <>
      <canvas ref={canvas} width={source.value.width} height={source.value.height} aria-label="Grayscale recording frames" />
      <div className="preview-controls"><button className="button" onClick={() => setPlaying(!playing)}>
        {playing ? <Pause size={15} /> : <Play size={15} />}{playing ? "Pause" : "Play preview"}</button>
        <span>{source.value.frames.length} verified frames · {source.value.fps} fps</span></div>
    </> : <ResultState error={source.error} loading={!source.error} reload={source.reload} />}
  </dialog>;
}
