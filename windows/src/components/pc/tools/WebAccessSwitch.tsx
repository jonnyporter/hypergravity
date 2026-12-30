import { SwitchRow } from "../../mac";
import { toggleWeb, useTools } from "./store";

export function WebAccessSwitch() {
  const web = useTools((state) => state.snapshot?.web);
  const ready = useTools((state) => state.isSupported && state.isReachable && !state.isSavingWeb);
  return (
    <SwitchRow
      title="Web search and reading"
      note="Search terms and page addresses go online. Ask and Plan keep web tools off."
      isOn={web?.enabled === true}
      disabled={!web || !ready}
      onChange={(enabled) => void toggleWeb(enabled)}
    />
  );
}
