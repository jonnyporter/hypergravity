import { MenuButton, type MenuEntry } from "../mac";
import type { RequestView, Rules } from "./mergeWork";
import type { SavedView } from "./model";

export const VIEWS: Array<{ value: RequestView; title: string }> = [
  { value: "mine", title: "Mine" },
  { value: "review", title: "Needs review" },
  { value: "open", title: "All open" },
];

export interface SavedViewsProps {
  saved: SavedView[];
  /** Null for issues, which have no views of their own. */
  scope: RequestView | null;
  query: string;
  onChoose: (query: string, view: RequestView | null) => void;
  onEdit: (rules: Rules) => void;
}

/** The searches that were kept for this project. */
export function SavedViews({ saved, scope, query, onChoose, onEdit }: SavedViewsProps) {
  const current: SavedView = { scope: scope ?? "issues", query: query.trim() };
  const viewOf = (one: SavedView) => VIEWS.find(({ value }) => value === one.scope);
  const choices = saved.filter((one) => (scope ? viewOf(one) : one.scope === "issues"));
  const isSaved = saved.some((one) => one.scope === current.scope && one.query === current.query);
  const entries: MenuEntry[] = choices.map((one) => ({
    title: [viewOf(one)?.title, one.query].filter(Boolean).join(" · "),
    onChoose: () => onChoose(one.query, viewOf(one)?.value ?? null),
  }));
  if (entries.length > 0) entries.push("line");
  entries.push(
    isSaved
      ? { title: "Remove this view", icon: "trash", onChoose: () => onEdit({ forget_view: current }) }
      : {
          title: "Save this view",
          icon: "bookmark",
          disabled: (!scope && !current.query) || current.query.length > 200,
          onChoose: () => onEdit({ save_view: current }),
        }
  );
  return <MenuButton icon="bookmark" label="Saved views" entries={entries} />;
}
