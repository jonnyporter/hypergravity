import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../../api/client";
import { app, wordsOf } from "../../state/app";
import { askSure } from "../../state/window";
import { Menu } from "../mac";

const MOST_BYTES = 262_144;
const MOST_PIXELS = 2048;
const REFUSED = "Choose a PNG or JPEG up to 256 KB and 2,048 pixels per side.";

/** The file in base64, or null if the helper would not take it. */
async function readImage(file: File): Promise<string | null> {
  if (!["image/png", "image/jpeg"].includes(file.type) || file.size > MOST_BYTES) return null;
  const picture = await createImageBitmap(file).catch(() => null);
  const fits = picture !== null && Math.max(picture.width, picture.height) <= MOST_PIXELS;
  picture?.close();
  if (!fits) return null;
  return new Promise((resolve) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",")[1] ?? null);
    reader.onerror = () => resolve(null);
    reader.readAsDataURL(file);
  });
}

/** The picture of a project or its first letter, with a menu that changes it. */
export function EditableIcon({ path, name }: { path: string; name: string }) {
  const [image, setImage] = useState("");
  const [at, setAt] = useState<{ x: number; y: number } | null>(null);
  const picker = useRef<HTMLInputElement>(null);
  const close = useCallback(() => setAt(null), []);

  useEffect(() => {
    let isOver = false;
    setImage("");
    void api
      .getProjectIcon(path)
      .then((reply) => !isOver && setImage(reply.image ?? ""))
      .catch(() => {});
    return () => {
      isOver = true;
    };
  }, [path]);

  const save = async (encoded: string) => {
    try {
      setImage((await api.setProjectIcon(path, encoded)).image ?? "");
      app.set(({ iconChanges }) => ({ iconChanges: iconChanges + 1 }));
    } catch (error) {
      app.set({ problem: wordsOf(error) });
    }
  };
  const remove = () =>
    askSure({ title: "Remove project image?", body: "", confirmLabel: "Remove", destructive: true, undoNote: "You can choose another image.", onConfirm: () => save("") });

  return (
    <>
      <button
        type="button"
        className="project-icon"
        aria-label="Choose project image"
        aria-haspopup="menu"
        title="Choose project image"
        onClick={(event) => {
          const box = event.currentTarget.getBoundingClientRect();
          setAt({ x: box.left, y: box.bottom + 4 });
        }}
      >
        {image ? <img src={image} alt="" /> : name.slice(0, 1).toUpperCase()}
      </button>
      <Menu
        at={at}
        onClose={close}
        entries={[
          { title: "Choose project image", icon: "picture", onChoose: () => picker.current?.click() },
          ...(image ? [{ title: "Remove project image", icon: "trash" as const, removes: true, onChoose: remove }] : []),
        ]}
      />
      <input
        ref={picker}
        type="file"
        accept="image/png,image/jpeg"
        hidden
        onChange={(event) => {
          const file = event.target.files?.[0];
          event.target.value = "";
          if (file) void readImage(file).then((encoded) => (encoded ? save(encoded) : app.set({ problem: REFUSED })));
        }}
      />
    </>
  );
}
