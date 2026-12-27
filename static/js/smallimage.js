// A poster's small version (post-v1 #56), made in the editor's browser: a JPEG at most SMALL_WIDTH wide, drawn on a
// canvas. The limits are the server's (images.py; tests/test_small_images.py keeps them equal). No DOM at import.
export const SMALL_WIDTH = 480;
export const MAX_SMALL_HEIGHT = 2400;
export const MAX_SMALL_BYTES = 512 * 1024;
const QUALITIES = [0.82, 0.7, 0.55];

// The original's size -> the small version's: the same shape, never enlarged.
export function smallSize(width, height) {
  const w = Math.min(SMALL_WIDTH, width);
  return { width: w, height: Math.max(1, Math.round((height * w) / width)) };
}

const toJpeg = (canvas, quality) => new Promise(resolve => canvas.toBlob(resolve, "image/jpeg", quality));

// An image File or Blob -> the small JPEG Blob, or null when this browser can't make one that the server would take.
// The poster is then shown from its original. createImageBitmap decodes the bytes without loading a URL, so the CSP
// needs nothing new, and it turns a photo the way its EXIF says.
export async function makeSmall(blob) {
  let bitmap = null;
  try {
    bitmap = await createImageBitmap(blob);
    const { width, height } = smallSize(bitmap.width, bitmap.height);
    if (height > MAX_SMALL_HEIGHT) return null;
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const pen = canvas.getContext("2d");
    pen.fillStyle = "white"; // JPEG has no transparency
    pen.fillRect(0, 0, width, height);
    pen.imageSmoothingQuality = "high";
    pen.drawImage(bitmap, 0, 0, width, height);
    for (const quality of QUALITIES) {
      const out = await toJpeg(canvas, quality);
      if (out && out.type === "image/jpeg" && out.size <= MAX_SMALL_BYTES) return out;
    }
    return null;
  } catch {
    return null;
  } finally {
    bitmap?.close();
  }
}
