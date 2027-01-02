/* The cropped preview of one image in the Image QC drawer, cut from the visit's existing screenshot (no new file, so
   nothing outside the 500 MB evidence cap). The visit's screenshot is the top of the page: the full width of the
   device's screen, from the top, up to two screens tall (qc6/workers/visit.py). The browser check stores the image's
   place on the page (`position`, page coordinates, the same whatever the scroll) and its drawn box (`box`). */

/** The visit's screen widths in CSS pixels, as qc6/workers/visit.py DEVICES sets them. */
export const SCREEN_WIDTH: Record<string, number> = { desktop: 1366, mobile: 412 };
/** Page around the image kept in the preview, in CSS pixels. */
export const MARGIN = 24;

export type Crop =
  | { ok: true; sx: number; sy: number; sw: number; sh: number;      // the part of the screenshot, in its own pixels
      mark: { x: number; y: number; w: number; h: number };          // the image inside that part, same pixels
      partly: boolean }                                              // the image goes on below or beside the screenshot
  | { ok: false; why: string };

const num = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);

/** Where to cut the screenshot (natural size `nw` x `nh` pixels) for the image at `position` with drawn `box`. */
export function cropRect(position: unknown, box: unknown, device: unknown, nw: number, nh: number): Crop {
  const vw = SCREEN_WIDTH[String(device)];
  if (!vw) return { ok: false, why: "The check didn't record which screen the image was measured on." };
  const p = Array.isArray(position) ? position.map(num) : [];
  const b = Array.isArray(box) ? box.map(num) : [];
  const [x, y] = p, [w, h] = b;
  if (x === null || y === null || x === undefined || y === undefined || !w || !h || w <= 0 || h <= 0)
    return { ok: false, why: "The check didn't record where the image is on the page." };
  if (!(nw > 0) || !(nh > 0)) return { ok: false, why: "The screenshot could not be read." };
  const scale = nw / vw;                              // screenshot pixels per CSS pixel (the device's pixel ratio)
  const shotW = vw, shotH = nh / scale;               // what the screenshot covers, in CSS pixels
  if (y >= shotH || x >= shotW || x + w <= 0 || y + h <= 0)
    return { ok: false, why: `The image is further down the page than the screenshot shows (the top ${Math.round(shotH)} px).` };
  const left = Math.max(0, x - MARGIN), top = Math.max(0, y - MARGIN);
  const right = Math.min(shotW, x + w + MARGIN), bottom = Math.min(shotH, y + h + MARGIN);
  const px = (v: number) => Math.round(v * scale);
  return { ok: true, sx: px(left), sy: px(top), sw: Math.max(1, px(right - left)), sh: Math.max(1, px(bottom - top)),
    mark: { x: px(x - left), y: px(y - top), w: px(w), h: px(h) },
    partly: x < 0 || y < 0 || x + w > shotW || y + h > shotH };
}
