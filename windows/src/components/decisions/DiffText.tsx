import type { ChangedFile } from "../../types/hypergravity";

/** "+13 -4" in the colors of a comparison. */
export function DiffCounts({ added, removed }: { added: number; removed: number }) {
  return (
    <span className="diff-counts" aria-label={`${added} added, ${removed} removed`}>
      {(added > 0 || removed === 0) && <span className="is-added">+{added}</span>}
      {removed > 0 && <span className="is-removed">-{removed}</span>}
    </span>
  );
}

interface Line {
  kind: "added" | "removed" | "same" | "place";
  number: number | null;
  text: string;
}

function linesOf(diff: string): Line[] {
  const lines: Line[] = [];
  let before = 0;
  let after = 0;
  let isInside = false;
  for (const raw of diff.replace(/\n$/, "").split("\n")) {
    const place = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@ ?(.*)$/.exec(raw);
    if (place) {
      if (isInside) lines.push({ kind: "place", number: null, text: place[3] });
      before = Number(place[1]);
      after = Number(place[2]);
      isInside = true;
    } else if (isInside && raw.startsWith("+")) lines.push({ kind: "added", number: after++, text: raw.slice(1) });
    else if (isInside && raw.startsWith("-")) lines.push({ kind: "removed", number: before++, text: raw.slice(1) });
    else if (isInside && raw.startsWith(" ")) {
      lines.push({ kind: "same", number: after++, text: raw.slice(1) });
      before++;
    }
  }
  return lines;
}

/** One changed file with its lines, their numbers and signs. */
export function DiffText({ file }: { file: ChangedFile }) {
  const lines = linesOf(file.diff ?? "");
  const added = file.added ?? lines.filter((line) => line.kind === "added").length;
  const removed = file.removed ?? lines.filter((line) => line.kind === "removed").length;
  return (
    <section className="diff-file">
      <header>
        <span title={file.path}>{file.path}</span>
        <DiffCounts added={added} removed={removed} />
      </header>
      {lines.length > 0 && (
        <div className="diff-lines">
          <div>
            {lines.map((line, index) => (
              <div key={index} className={`is-${line.kind}`}>
                <i>{line.number}</i>
                <b>{line.kind === "added" ? "+" : line.kind === "removed" ? "-" : ""}</b>
                <span>{line.text}</span>
              </div>
            ))}
          </div>
        </div>
      )}
    </section>
  );
}
