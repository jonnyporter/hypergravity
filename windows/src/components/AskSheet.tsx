import { useWindow } from "../state/window";
import { Pill, Sheet } from "./mac";

/** A short word from the app itself, or a question with two answers. */
export function AskSheet() {
  const asked = useWindow((state) => state.asked);
  if (!asked) return null;
  return (
    <Sheet open onClose={() => asked.answer(false)} width={420} padding={26} label={asked.title}>
      <div className="mac-ask">
        <h2>{asked.title}</h2>
        <div className="mac-ask-answers">
          <Pill autoFocus onClick={() => asked.answer(false)}>{asked.no}</Pill>
          {asked.yes && <Pill filled onClick={() => asked.answer(true)}>{asked.yes}</Pill>}
        </div>
      </div>
    </Sheet>
  );
}
