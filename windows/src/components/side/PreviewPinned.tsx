import type { MessagePin } from "../../types/hypergravity";
import { FileLink } from "./spots";
import { HGIconButton } from "../Icons";
import { pinParts, pinTitle } from "./previewPins";
import { MOST_PINS } from "./previewPinStore";
import { Preview as Words } from "./words";
import "../../styles/preview.css";

/** What somebody pointed at in Preview, above the words of the message that it goes along with. A sent one stands on the right, and nothing can be removed from it. */
export function PreviewPinned({ pins, onRemove }: { pins: MessagePin[]; onRemove?: (pin: MessagePin) => void }) {
  return (
    <ul className={onRemove ? "preview-pins" : "preview-pins is-sent"}>
      {pins.slice(0, MOST_PINS).map((pin) => {
        const { lead, spot } = pinParts(pin);
        return (
          <li key={pin.id}>
            {pin.image_data_url?.startsWith("data:image/") && <img src={pin.image_data_url} alt="" draggable={false} />}
            <span title={pinTitle(pin)}>
              {lead}
              {spot && <>{lead && ", "}<FileLink spot={{ path: pin.source_file!, line: pin.source_line ?? undefined }}>{spot}</FileLink></>}
            </span>
            {onRemove && <HGIconButton icon="close" size={14} boxSize={26} label={Words.removePin} onClick={() => onRemove(pin)} />}
          </li>
        );
      })}
    </ul>
  );
}
