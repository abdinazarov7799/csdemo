import { useEffect, useState } from "react";
import type { MapInfo } from "../api/analytics";

export const RADAR = 1024;

/** World units -> radar pixel (0..1024) using the map's overview transform. */
export function toRadar(map: Pick<MapInfo, "pos_x" | "pos_y" | "scale">, x: number, y: number): [number, number] {
  return [(x - map.pos_x) / map.scale, (map.pos_y - y) / map.scale];
}

export const isLower = (map: MapInfo | null | undefined, z: number) =>
  !!map && map.lower_max_z !== null && z < map.lower_max_z;

/** Loads an image; null while loading or when missing (radar not installed). */
export function useImage(url: string | null | undefined): HTMLImageElement | null {
  const [img, setImg] = useState<HTMLImageElement | null>(null);
  useEffect(() => {
    setImg(null);
    if (!url) return;
    const im = new Image();
    let alive = true;
    im.onload = () => alive && setImg(im);
    im.onerror = () => alive && setImg(null);
    im.src = url;
    return () => {
      alive = false;
    };
  }, [url]);
  return img;
}

/** Width of an element, tracked with ResizeObserver. */
export function useWidth(ref: React.RefObject<HTMLElement>, fallback = 640): number {
  const [w, setW] = useState(fallback);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    setW(Math.floor(el.getBoundingClientRect().width) || fallback);
    const ro = new ResizeObserver((entries) => {
      const cw = Math.floor(entries[0].contentRect.width);
      if (cw > 0) setW(cw);
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [ref, fallback]);
  return w;
}

export const SIDE_COLOR = { CT: "#5fa8e8", T: "#e6a23c" } as const;

/** Draws the radar (or a dark placeholder grid) into a 1024-space transform. */
export function drawRadarBackground(ctx: CanvasRenderingContext2D, img: HTMLImageElement | null, size: number) {
  ctx.fillStyle = "#0d1117";
  ctx.fillRect(0, 0, size, size);
  if (img) {
    ctx.drawImage(img, 0, 0, size, size);
    return;
  }
  ctx.strokeStyle = "rgba(255,255,255,0.05)";
  ctx.lineWidth = 1;
  for (let i = 0; i <= 16; i++) {
    const p = (i / 16) * size;
    ctx.beginPath();
    ctx.moveTo(p, 0);
    ctx.lineTo(p, size);
    ctx.moveTo(0, p);
    ctx.lineTo(size, p);
    ctx.stroke();
  }
}
