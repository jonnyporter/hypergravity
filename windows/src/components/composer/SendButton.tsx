import { useState } from "react";
import { useKeys } from "../../state/keymap";
import { HGDiscButton } from "../Icons";
import { Menu } from "../mac";

/** Sends what stands in the box, or stops what is under way. A right click queues it for tonight. */
export function SendButton({ label, isStop = false, isTonight = false, filled, disabled, onTonight, onClick }: {
  label: string;
  isStop?: boolean;
  isTonight?: boolean;
  filled: boolean;
  disabled?: boolean;
  onTonight?: () => void;
  onClick: () => void;
}) {
  const sends = useKeys("send");
  const stops = useKeys("stop");
  const [menu, setMenu] = useState<{ x: number; y: number } | null>(null);
  return (
    <span
      onContextMenu={(event) => {
        event.preventDefault();
        if (onTonight) setMenu({ x: event.clientX, y: event.clientY });
      }}
    >
      <HGDiscButton icon={isStop ? "stop" : isTonight ? "moon" : "send"} label={label} shortcut={isStop ? stops : sends} filled={filled} disabled={disabled} onClick={onClick} />
      <Menu at={menu} entries={onTonight ? [{ title: "Queue for tonight", onChoose: onTonight }] : []} onClose={() => setMenu(null)} />
    </span>
  );
}
