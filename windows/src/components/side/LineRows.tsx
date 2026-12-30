import type { DiffLine } from "./diff";
import { names } from "./parts";
import { Changes } from "./words";

/** From the first letter that differs to the last one, for each of two lines. */
export type Mark = [from: number, to: number];

export function difference(a: string, b: string): [Mark, Mark] {
  const most = Math.min(a.length, b.length);
  let start = 0;
  while (start < most && a[start] === b[start]) start += 1;
  let end = 0;
  while (end < most - start && a[a.length - 1 - end] === b[b.length - 1 - end]) end += 1;
  return [
    [start, a.length - end],
    [start, b.length - end],
  ];
}

export const numberWidth = (highest: number) => Math.max(42, String(highest).length * 8.4 + 12.6);
const spoken = ({ kind, text }: DiffLine) => (kind === "added" ? Changes.added(text) : kind === "removed" ? Changes.removed(text) : text);

/** Lines of a change by themselves, where nothing can be done with them. */
export function LineRows({ lines, marks, width }: { lines: DiffLine[]; marks?: Mark[]; width: number }) {
  return (
    <div className="side-lines" style={{ ["--number" as string]: `${width}px` }}>
      {lines.map((line, index) => {
        const [from, to] = marks?.[index] ?? [0, 0];
        const text = (part: string) => part.replace(/\t/g, "    ");
        return (
          <div key={index} className={names("side-line", `is-${line.kind}`)} aria-label={spoken(line)}>
            <span className="side-line-number">{line.number ?? ""}</span>
            <span className="side-line-sign">{line.kind === "added" ? "+" : line.kind === "removed" ? "-" : ""}</span>
            <span className="side-line-text">
              {to > from ? (
                <>
                  {text(line.text.slice(0, from))}
                  <mark>{text(line.text.slice(from, to))}</mark>
                  {text(line.text.slice(to))}
                </>
              ) : (
                text(line.text)
              )}
            </span>
          </div>
        );
      })}
    </div>
  );
}
