import { isPictureName } from "../../model/dropped";

/** How many pictures one message takes, and how large each may be so that they fit into one. */
export const MOST_PICTURES = 20;
const BUDGET = 420_000;
const TRIES: Array<[edge: number, quality: number]> = [[1280, 0.78], [1280, 0.55], [960, 0.5], [720, 0.45], [480, 0.4]];

export const isPicture = (file: File): boolean => (file.type.startsWith("image/") && file.type !== "image/svg+xml") || isPictureName(file.name);

/** As a JPEG that is within its share of a message: first with less quality, then smaller. */
export async function encodePicture(file: Blob): Promise<string | null> {
  try {
    const picture = await createImageBitmap(file);
    const canvas = document.createElement("canvas");
    let url = "";
    for (const [edge, quality] of TRIES) {
      const scale = Math.min(1, edge / Math.max(picture.width, picture.height));
      canvas.width = Math.max(1, Math.round(picture.width * scale));
      canvas.height = Math.max(1, Math.round(picture.height * scale));
      const context = canvas.getContext("2d");
      if (!context) return null;
      // A JPEG has no clear parts, and black ones would hide dark text.
      context.fillStyle = "#fff";
      context.fillRect(0, 0, canvas.width, canvas.height);
      context.drawImage(picture, 0, 0, canvas.width, canvas.height);
      url = canvas.toDataURL("image/jpeg", quality);
      if ((url.length * 3) / 4 <= BUDGET) break;
    }
    picture.close();
    return url;
  } catch {
    return null;
  }
}
