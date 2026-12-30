import { useState } from "react";
import { number } from "../../model/words";
import { openFile } from "../../state/window";
import { Quiet } from "../mac";
import type { ChangedFile, FileDiff, LineComment } from "./diff";
import { DiffBody, type DiffActions } from "./DiffBody";
import { Counts } from "./parts";
import { Screen } from "./words";

/** One file's change: its name, how much, and the lines. A long one ends with a button that says how much more there is. */
export function DiffBox({ path, diff, limit = 14, file, comments, actions }: {
  path: string;
  diff: FileDiff;
  limit?: number;
  file?: ChangedFile;
  comments?: LineComment[];
  actions?: DiffActions;
}) {
  const [showsAll, setShowsAll] = useState(false);
  const isCut = !showsAll && diff.lineCount > limit + 3;
  return (
    <div className="side-box">
      <div className="side-box-head">
        <button type="button" className="side-path" title={path} onClick={() => openFile({ path, line: diff.firstLine })}>
          <bdi>{path}</bdi>
        </button>
        <Counts added={diff.added} removed={diff.removed} />
      </div>
      <DiffBody places={diff.places} path={path} side={14} limit={isCut ? limit : undefined} file={file} comments={comments} actions={actions} />
      {isCut && (
        <div className="side-box-more">
          <Quiet row onClick={() => setShowsAll(true)}>{Screen.labelShowAllLines(number(diff.lineCount))}</Quiet>
        </div>
      )}
    </div>
  );
}
